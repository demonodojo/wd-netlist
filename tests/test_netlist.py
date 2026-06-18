from wd_netlist.geometry import SegmentGrid, SpatialGrid, UnionFind, snap
from wd_netlist.models import Net, Segment, Word
from wd_netlist.netlist import build_netlist
from wd_netlist.scene import (
    DrawElement,
    Scene,
    TextSpan,
    samples_diff_fraction,
)


class TestUnionFind:
    def test_groups_connected_elements(self):
        uf = UnionFind()
        uf.union("a", "b")
        uf.union("b", "c")
        assert uf.find("a") == uf.find("c")

    def test_keeps_disjoint_elements_separate(self):
        uf = UnionFind()
        uf.union("a", "b")
        uf.union("x", "y")
        assert uf.find("a") != uf.find("x")


class TestSnap:
    def test_near_points_snap_to_same_node(self):
        assert snap((10.1, 20.2), 1.5) == snap((10.6, 19.9), 1.5)

    def test_far_points_snap_to_different_nodes(self):
        assert snap((0, 0), 1.5) != snap((10, 10), 1.5)


class TestSpatialGrid:
    def test_finds_point_within_radius(self):
        grid = SpatialGrid(cell=5.0)
        grid.add((0.0, 0.0), "net-a")
        assert grid.nearest_within((2.0, 2.0), 5.0) == "net-a"

    def test_returns_none_when_out_of_radius(self):
        grid = SpatialGrid(cell=5.0)
        grid.add((0.0, 0.0), "net-a")
        assert grid.nearest_within((100.0, 100.0), 5.0) is None


class TestSegmentGrid:
    def test_finds_segment_by_body_not_endpoint(self):
        grid = SegmentGrid(cell=10.0)
        grid.add((0.0, 0.0), (100.0, 0.0), "wire-a")
        # query near the middle of the wire, far from both endpoints
        assert grid.nearest_within((50.0, 3.0), 10.0) == "wire-a"

    def test_returns_none_when_out_of_radius(self):
        grid = SegmentGrid(cell=10.0)
        grid.add((0.0, 0.0), (100.0, 0.0), "wire-a")
        assert grid.nearest_within((50.0, 40.0), 10.0) is None

    def test_picks_nearest_of_two_parallel_segments(self):
        grid = SegmentGrid(cell=10.0)
        grid.add((0.0, 0.0), (100.0, 0.0), "near")
        grid.add((0.0, 30.0), (100.0, 30.0), "far")
        assert grid.nearest_within((50.0, 5.0), 10.0) == "near"


class TestBuildNetlist:
    def test_two_separate_wires_form_two_nets(self):
        # wire 1: (0,0)->(10,0)->(20,0) ; wire 2: far away
        segments = [
            Segment((0, 0), (10, 0)),
            Segment((10, 0), (20, 0)),
            Segment((100, 100), (110, 100)),
        ]
        result = build_netlist(segments, [], snap_tol=1.0)
        assert len(result.nets) == 2

    def test_touching_segments_merge_into_one_net(self):
        segments = [
            Segment((0, 0), (10, 0)),
            Segment((10, 0), (10, 10)),
        ]
        result = build_netlist(segments, [], snap_tol=1.0)
        assert len(result.nets) == 1
        assert result.nets[0].segment_count == 2

    def test_label_attaches_to_nearest_net(self):
        segments = [Segment((0, 0), (10, 0))]
        words = [Word(text="WH-0,5", x0=9, y0=-1, x1=11, y1=1)]  # center ~ (10,0)
        result = build_netlist(segments, words, snap_tol=1.0, label_tol=5.0)
        assert result.nets[0].labels == ["WH-0,5"]
        assert result.unmatched_labels == []

    def test_label_on_wire_body_attaches(self):
        # label sits at the middle of a long wire, far from both endpoints;
        # node-only association would miss it, body association attaches it.
        segments = [Segment((0, 0), (100, 0))]
        words = [Word(text="GND", x0=48, y0=-2, x1=52, y1=2)]  # center ~ (50,0)
        result = build_netlist(segments, words, snap_tol=1.0, label_tol=8.0)
        assert result.nets[0].labels == ["GND"]
        assert result.unmatched_labels == []

    def test_far_label_is_unmatched(self):
        segments = [Segment((0, 0), (10, 0))]
        words = [Word(text="X99", x0=500, y0=500, x1=510, y1=510)]
        result = build_netlist(segments, words, snap_tol=1.0, label_tol=5.0)
        assert result.unmatched_labels == ["X99"]

    def test_min_seg_len_discards_noise(self):
        segments = [
            Segment((0, 0), (10, 0)),
            Segment((50, 50), (50.01, 50.0)),  # micro segment
        ]
        result = build_netlist(segments, [], min_seg_len=0.3)
        assert result.segment_count == 1

    def test_max_width_filters_thick_strokes(self):
        segments = [
            Segment((0, 0), (10, 0), width=0.5),
            Segment((50, 0), (60, 0), width=4.0),
        ]
        result = build_netlist(segments, [], max_width=1.0)
        assert result.segment_count == 1

    def test_stats_reports_counts(self):
        segments = [Segment((0, 0), (10, 0))]
        words = [Word(text="A", x0=9, y0=-1, x1=11, y1=1)]
        stats = build_netlist(segments, words, label_tol=5.0).stats()
        assert stats["segments"] == 1
        assert stats["nets"] == 1
        assert stats["labels_matched"] == 1


class TestDecorationFilter:
    def _blob(self):
        # a 12x12 grid of distinct nodes joined in a snake -> 144 nodes packed
        # into a ~11x11 box: a dense illustration-like blob (high node density)
        side = 12
        pts = [(float(x), float(y)) for y in range(side) for x in range(side)]
        return [Segment(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]

    def test_dense_blob_is_flagged_and_excluded(self):
        segs = self._blob()
        words = [Word(text="PART", x0=2, y0=2, x1=3, y1=3)]
        result = build_netlist(segs, words, snap_tol=1.0, label_tol=10.0,
                               decoration_density=0.1)
        net = result.nets[0]
        assert net.is_decoration is True
        assert result.labeled_nets() == []          # dropped from labeled output
        assert result.stats()["nets_decoration"] == 1

    def test_sparse_wire_not_flagged(self):
        # one long wire over ~200pt -> low density
        segs = [Segment((0, 0), (100, 0)), Segment((100, 0), (200, 0))]
        result = build_netlist(segs, [], snap_tol=1.0, decoration_density=0.1)
        assert result.nets[0].is_decoration is False

    def test_off_by_default(self):
        segs = self._blob()
        result = build_netlist(segs, [], snap_tol=1.0)
        assert all(not n.is_decoration for n in result.nets)


class TestJunctionSemantics:
    # horizontal wire split at x=10, vertical wire split at y=0, sharing (10,0)
    HSEGS = [Segment((0, 0), (10, 0)), Segment((10, 0), (20, 0))]
    VSEGS = [Segment((10, -10), (10, 0)), Segment((10, 0), (10, 10))]

    def test_crossing_without_dot_stays_two_nets(self):
        segs = self.HSEGS + self.VSEGS
        result = build_netlist(segs, [], snap_tol=1.0, junctions=[])
        assert len(result.nets) == 2

    def test_crossing_with_dot_merges(self):
        segs = self.HSEGS + self.VSEGS
        result = build_netlist(segs, [], snap_tol=1.0, junctions=[(10.0, 0.0)])
        assert len(result.nets) == 1

    def test_t_joint_merges_without_dot(self):
        # straight wire through (10,0) plus a branch ending there -> 3 ends -> T
        segs = self.HSEGS + [Segment((10, 0), (10, 10))]
        result = build_netlist(segs, [], snap_tol=1.0, junctions=[])
        assert len(result.nets) == 1

    def test_corner_merges_without_dot(self):
        # two segments meeting at a corner (degree 2) stay connected
        segs = [Segment((0, 0), (10, 0)), Segment((10, 0), (10, 10))]
        result = build_netlist(segs, [], snap_tol=1.0, junctions=[])
        assert len(result.nets) == 1

    def test_dotted_tee_tap_on_segment_interior_merges(self):
        # through-wire is ONE segment; a branch ends on its middle with a dot
        through = Segment((0, 0), (20, 0))
        branch = Segment((10, 0), (10, 10))
        result = build_netlist([through, branch], [], snap_tol=1.0,
                               junctions=[(10.0, 0.0)])
        assert len(result.nets) == 1

    def test_undotted_tee_tap_stays_separate(self):
        # same geometry, no dot -> not an electrical tap, stays two nets
        through = Segment((0, 0), (20, 0))
        branch = Segment((10, 0), (10, 10))
        result = build_netlist([through, branch], [], snap_tol=1.0, junctions=[])
        assert len(result.nets) == 2

    def test_dotted_endpoint_near_but_not_touching_stays_separate(self):
        # branch ends 5pt away from the through-wire even with a dot -> no tap
        through = Segment((0, 0), (20, 0))
        branch = Segment((10, 5), (10, 15))
        result = build_netlist([through, branch], [], snap_tol=1.0,
                               junctions=[(10.0, 5.0)])
        assert len(result.nets) == 2

    def test_legacy_merges_crossing(self):
        # without junctions, the crossing still merges (legacy behaviour)
        segs = self.HSEGS + self.VSEGS
        result = build_netlist(segs, [], snap_tol=1.0)
        assert len(result.nets) == 1


class TestSceneSerialization:
    def _scene(self):
        return Scene(
            width=600.0, height=800.0, rotation=90,
            drawings=[
                DrawElement("l", points=((0.0, 0.0), (10.0, 0.0)),
                            width=0.5, color=(1.0, 0.0, 0.0), dashes="[] 0"),
                DrawElement("c", points=((0.0, 0.0), (1.0, 2.0), (3.0, 4.0), (5.0, 6.0)),
                            width=0.4, color=(0.0, 0.0, 0.0)),
                DrawElement("re", rect=(1.0, 2.0, 3.0, 4.0),
                            fill=(0.2, 0.2, 0.2), closed=True, path=7),
            ],
            texts=[TextSpan(text="X16", bbox=(5.0, 6.0, 25.0, 16.0),
                            origin=(5.0, 16.0), size=8.0, font="Helvetica",
                            color=(0.0, 0.0, 1.0), dir=(0.0, -1.0))],
        )

    def test_scene_roundtrips_through_dict(self):
        scene = self._scene()
        back = Scene.from_dict(scene.to_dict())
        assert back.to_dict() == scene.to_dict()
        assert back.width == 600.0 and back.rotation == 90
        assert len(back.drawings) == 3 and len(back.texts) == 1
        # path grouping (fills) and text direction survive serialization
        assert back.drawings[2].path == 7
        assert back.texts[0].dir == (0.0, -1.0)

    def test_scene_image_roundtrips_base64(self):
        from wd_netlist.scene import SceneImage
        img = SceneImage(bbox=(10.0, 20.0, 110.0, 70.0), ext="jpeg",
                         data=b"\x00\x01\xff\xfe binary data")
        back = SceneImage.from_dict(img.to_dict())
        assert back.bbox == (10.0, 20.0, 110.0, 70.0)
        assert back.ext == "jpeg"
        assert back.data == b"\x00\x01\xff\xfe binary data"

    def test_scene_with_image_roundtrips_and_stats(self):
        from wd_netlist.scene import SceneImage
        scene = self._scene()
        scene.images.append(SceneImage(bbox=(0.0, 0.0, 50.0, 50.0),
                                       ext="png", data=b"abc"))
        back = Scene.from_dict(scene.to_dict())
        assert len(back.images) == 1 and back.images[0].data == b"abc"
        assert back.stats()["images"] == 1

    def test_text_dir_defaults_horizontal(self):
        # a scene dict without "dir" loads as horizontal (backward compatible)
        ts = TextSpan.from_dict({"text": "A", "bbox": [0, 0, 1, 1],
                                 "origin": [0, 1], "size": 8.0})
        assert ts.dir == (1.0, 0.0)

    def test_rotate_for_dir(self):
        from wd_netlist.extract import _rotate_for_dir
        # verified against the original 90°-rotated title block: dir (0,-1)->90
        assert _rotate_for_dir((1.0, 0.0)) == 0
        assert _rotate_for_dir((0.0, -1.0)) == 90
        assert _rotate_for_dir((-1.0, 0.0)) == 180
        assert _rotate_for_dir((0.0, 1.0)) == 270

    def test_scene_stats(self):
        st = self._scene().stats()
        assert st["drawings"] == 3
        assert st["drawing_kinds"] == {"l": 1, "c": 1, "re": 1}
        assert st["fills"] == 1
        assert st["texts"] == 1


class TestLabelClassification:
    def test_wire_color_gauge(self):
        from wd_netlist.export import classify_label
        for t in ("BK-2,5", "RD-0,5", "(YE-2,5)", "AM-2,5"):
            assert classify_label(t) == "wire", t

    def test_bare_color(self):
        from wd_netlist.export import classify_label
        assert classify_label("BK") == "color"
        assert classify_label("YE") == "color"

    def test_ambiguous_color_word_is_prose(self):
        from wd_netlist.export import classify_label
        # "OR" collides with the English conjunction in title-block prose; the
        # stopword reading wins. Colour+gauge still classifies as a wire.
        assert classify_label("OR") == "other"
        assert classify_label("OR-1,0") == "wire"

    def test_pins(self):
        from wd_netlist.export import classify_label
        assert classify_label("1") == "pin"
        assert classify_label("13") == "pin"

    def test_three_digit_numbers_are_not_pins(self):
        from wd_netlist.export import classify_label
        # 3-digit tokens are dimensions / codes, never connector pins here
        assert classify_label("747") != "pin"
        assert classify_label("315") != "pin"

    def test_connectors(self):
        from wd_netlist.export import classify_label
        for t in ("X16", "A1", "C10", "X12'", "B2'"):
            assert classify_label(t) == "connector", t

    def test_partnums_and_housing(self):
        from wd_netlist.export import classify_label
        assert classify_label("HSG24W") == "partnum"
        for t in ("183025-1", "1318917-1", "KJ0044225", "0430300001"):
            assert classify_label(t) == "partnum", t

    def test_vendor_and_other(self):
        from wd_netlist.export import classify_label
        assert classify_label("TE") == "vendor"
        assert classify_label("PN:") == "vendor"
        assert classify_label("TE:") == "vendor"
        assert classify_label("MOLEX:") == "vendor"
        assert classify_label("Sanz") == "vendor"
        assert classify_label("+") == "other"
        assert classify_label("") == "other"

    def test_signals(self):
        from wd_netlist.export import classify_label
        for t in ("GND", "+15", "5V", "CAN1-L", "CAN1-H", "SIGNAL+", "B+", "D-"):
            assert classify_label(t) == "signal", t

    def test_function_names_are_signals(self):
        from wd_netlist.export import classify_label
        for t in ("TMP", "HEAT", "CLUTCH", "PUMP", "DIAGN", "COMPR"):
            assert classify_label(t) == "signal", t

    def test_note_words_and_short_tokens_stay_other(self):
        from wd_netlist.export import classify_label
        for t in ("more", "than", "to", "M", "R", "AC"):  # lowercase or len<3
            assert classify_label(t) == "other", t

    def test_boilerplate_caps_words_are_not_signals(self):
        from wd_netlist.export import classify_label
        # title-block / disclaimer prose must not become "signal" via the
        # all-caps fallback
        for t in ("THE", "NOT", "SHALL", "DISCLOSED", "DIMENSIONS", "DRAWING",
                  "REVISION", "PROPRIETARY", "WITHOUT", "INFORMATION"):
            assert classify_label(t) == "other", t

    def test_signal_keyword_requires_boundary(self):
        from wd_netlist.export import classify_label
        # keyword prefix must be followed by a non-letter (or end), so real
        # signals match but English words that merely start with one do not
        assert classify_label("ACCORDING") == "other"   # not ACC signal
        assert classify_label("CAN1-L") == "signal"
        assert classify_label("CAN") == "signal"
        assert classify_label("SIGNAL+") == "signal"

    def test_more_vendor_tokens(self):
        from wd_netlist.export import classify_label
        for t in ("DELPHI", "APTIV", "DIN", "ISO", "TYCO"):
            assert classify_label(t) == "vendor", t

    def test_ratings(self):
        from wd_netlist.export import classify_label
        for t in ("20A", "3A", "25A"):
            assert classify_label(t) == "rating", t

    def test_two_tone_wire_and_relay_pin(self):
        from wd_netlist.export import classify_label
        assert classify_label("YE/WH-0,5") == "wire"
        assert classify_label("87a") == "pin"

    def test_terminal_graph_edges(self):
        from wd_netlist.export import build_terminal_graph
        # one wire from A1.1 to B2.2; connectors labeled near their pins
        segs = [Segment((0, 0), (100, 0))]
        words = [
            Word("A1", -2, 8, 6, 16), Word("1", -2, -8, 6, 0),    # connector A1, pin 1 near (0,0)
            Word("B2", 96, 8, 104, 16), Word("2", 96, -8, 104, 0),  # connector B2, pin 2 near (100,0)
            Word("BK-2,5", 45, -6, 60, 4),                          # wire colour on the net
        ]
        nl = build_netlist(segs, words, label_tol=12.0)
        terminals, connections = build_terminal_graph(nl, words, label_tol=12.0)
        names = {t["connector"] + "." + t["pin"] for t in terminals}
        assert names == {"A1.1", "B2.2"}
        assert len(connections) == 1
        c = connections[0]
        assert c["terminals"] == ["A1.1", "B2.2"]
        assert c["wire"] == "BK-2,5"

    def test_wire_color_via_segment_geometry(self):
        from wd_netlist.export import build_terminal_graph
        # two separate nets; each wire label sits on its own net's segment body
        segs = [Segment((0, 0), (100, 0)), Segment((0, 40), (100, 40))]
        words = [
            Word("A1", -2, 8, 6, 16), Word("1", -2, -8, 6, 0),       # A1.1 @ (0,0)
            Word("B1", 96, 8, 104, 16), Word("2", 96, -8, 104, 0),   # B1.2 @ (100,0)
            Word("RD-1,0", 48, -3, 60, 3),                           # on net 1 (y~0)
            Word("C1", -2, 48, 6, 56), Word("3", -2, 32, 6, 40),     # C1.3 @ (0,40)
            Word("D1", 96, 48, 104, 56), Word("4", 96, 32, 104, 40), # D1.4 @ (100,40)
            Word("GR-1,0", 48, 37, 60, 43),                          # on net 2 (y~40)
        ]
        nl = build_netlist(segs, words, snap_tol=1.0, label_tol=12.0)
        _, conns = build_terminal_graph(nl, words, label_tol=12.0,
                                        segments=segs, snap_tol=1.0, wire_tol=8.0)
        wires = {tuple(c["terminals"]): c["wire"] for c in conns}
        assert wires[("A1.1", "B1.2")] == "RD-1,0"
        assert wires[("C1.3", "D1.4")] == "GR-1,0"

    def test_one_pin_per_connector_collapses_clique(self):
        from wd_netlist.export import build_terminal_graph
        # net spans A1 (two pin labels near its left node) to B1; keep closest A1 pin
        segs = [Segment((0, 0), (100, 0))]
        words = [
            Word("A1", -4, 10, 4, 18),
            Word("1", -1, 1, 3, 5),     # A1.1 center ~ (1,3) dist ~3 to node (0,0)
            Word("2", -1, 7, 3, 11),    # A1.2 center ~ (1,9) dist ~9 -> dropped
            Word("B1", 96, 10, 104, 18),
            Word("3", 97, -3, 103, 1),  # B1.3 near (100,0)
        ]
        nl = build_netlist(segs, words, snap_tol=1.0, label_tol=14.0)
        _, conns = build_terminal_graph(nl, words, label_tol=14.0)
        assert len(conns) == 1
        # only the closest A1 pin survives, plus B1.3
        assert conns[0]["terminals"] == ["A1.1", "B1.3"]

    def test_vision_index(self):
        from wd_netlist.export import build_vision_index
        terminals = [
            {"connector": "X16", "pin": "1", "pos": [10, 20]},
            {"connector": "X16", "pin": "2", "pos": [10, 40]},
            {"connector": "A1", "pin": "3", "pos": [200, 50]},
            {"connector": None, "pin": "9", "pos": [5, 5]},   # no connector -> skipped
        ]
        connections = [{"net": 7, "wire": "BK-2,5", "terminals": ["X16.1", "A1.3"]}]
        idx = build_vision_index(terminals, connections, margin=10.0)
        names = {e["connector"] for e in idx}
        assert names == {"X16", "A1"}
        x16 = next(e for e in idx if e["connector"] == "X16")
        assert x16["pins"] == ["1", "2"]
        assert x16["bbox"] == [0.0, 10.0, 20.0, 50.0]   # over (10,20)+(10,40), +10
        assert x16["crop"] == "X16.png"
        assert x16["connections"] == connections          # touches X16.1

    def test_vision_index_extra_points_widen_bbox(self):
        from wd_netlist.export import build_vision_index
        terminals = [{"connector": "X16", "pin": "1", "pos": [10, 20]}]
        # a signal annotation sits 100pt below the pin; the crop must frame it
        idx = build_vision_index(terminals, [], margin=5.0,
                                 extra_points={"X16": [(10, 120)]})
        assert idx[0]["bbox"] == [5.0, 15.0, 15.0, 125.0]

    def test_connector_label_points_attribution(self):
        from wd_netlist.export import connector_label_points
        words = [
            Word("CN", 0, 0, 6, 7), Word("9", 0, -6, 5, 0),     # -> connector CN9
            Word("GND", 4, 40, 20, 47),                          # signal near CN9
            Word("BK-2,5", 200, 200, 220, 207),                  # far -> not attributed
        ]
        pts = connector_label_points(words, connector_max_dist=100.0)
        assert "CN9" in pts
        assert (12.0, 43.5) in pts["CN9"]                        # GND centre
        assert all(p[0] < 100 for p in pts["CN9"])               # far wire excluded

    def test_infer_component_type(self):
        from wd_netlist.export import infer_component_type
        # relay: DIN coil pins 85 & 86 present
        assert infer_component_type("CN3", ["1", "30", "85", "86", "87a"]) == "relay"
        # fuse: F-prefixed designator
        assert infer_component_type("F12", ["1", "2"]) == "fuse"
        # a big connector with pin "30" but no coil is not a relay
        assert infer_component_type("CN7", ["29", "30", "31"]) == "connector"
        assert infer_component_type("X16", ["1", "2"]) == "connector"

    def test_vision_index_includes_type(self):
        from wd_netlist.export import build_vision_index
        terminals = [
            {"connector": "CN3", "pin": "85", "pos": [0, 0]},
            {"connector": "CN3", "pin": "86", "pos": [0, 10]},
        ]
        idx = build_vision_index(terminals, [])
        assert idx[0]["type"] == "relay"

    def test_vision_index_safe_crop_name(self):
        from wd_netlist.export import build_vision_index
        idx = build_vision_index([{"connector": "X12'", "pin": "1", "pos": [0, 0]}], [])
        assert idx[0]["crop"] == "X12_.png"

    def test_terminal_graph_single_terminal_no_connection(self):
        from wd_netlist.export import build_terminal_graph
        segs = [Segment((0, 0), (100, 0))]
        words = [Word("A1", -2, 8, 6, 16), Word("1", -2, -8, 6, 0)]
        nl = build_netlist(segs, words, label_tol=12.0)
        _, connections = build_terminal_graph(nl, words, label_tol=12.0)
        assert connections == []

    def test_merge_split_designator_stacked(self):
        from wd_netlist.export import classify_label, merge_split_designators
        # "CN" with "8" stacked directly above it (the ZW0000233 layout)
        words = [Word("CN", 201.8, 1171.9, 206.8, 1179.1),
                 Word("8", 202.0, 1165.7, 206.0, 1172.0)]
        merged = merge_split_designators(words)
        assert len(merged) == 1
        assert merged[0].text == "CN8"
        assert classify_label(merged[0].text) == "connector"

    def test_merge_split_designator_side_by_side(self):
        from wd_netlist.export import merge_split_designators
        # "CN" with "20" directly to its left
        words = [Word("CN", 715.2, 1061.7, 722.4, 1066.6),
                 Word("20", 707.8, 1061.7, 714.8, 1066.6)]
        merged = merge_split_designators(words)
        assert [w.text for w in merged] == ["CN20"]

    def test_merge_split_designator_ignores_far_and_diagonal(self):
        from wd_netlist.export import merge_split_designators
        # number too far, and a diagonal number: neither should merge
        words = [Word("CN", 0, 0, 5, 7), Word("3", 0, -40, 5, -33),
                 Word("CON", 100, 100, 110, 107), Word("9", 108, 107, 112, 111)]
        merged = merge_split_designators(words)
        assert {w.text for w in merged} == {"CN", "3", "CON", "9"}

    def test_merge_split_designator_picks_nearest_number(self):
        from wd_netlist.export import merge_split_designators
        # the tight designator number (6pt) wins over a farther pin number (12pt)
        words = [Word("CN", 0, 0, 5, 7), Word("8", 0, -6, 5, 0),
                 Word("1", 0, 8, 5, 14)]
        merged = merge_split_designators(words)
        texts = {w.text for w in merged}
        assert "CN8" in texts and "1" in texts and "CN" not in texts

    def test_merge_split_designator_non_prefix_untouched(self):
        from wd_netlist.export import merge_split_designators
        # "GND" is not a connector prefix: must not swallow an adjacent number
        words = [Word("GND", 0, 0, 10, 7), Word("5", 0, -6, 5, 0)]
        merged = merge_split_designators(words)
        assert {w.text for w in merged} == {"GND", "5"}

    def test_build_resolution_prompt(self):
        from wd_netlist.export import build_resolution_prompt
        p = build_resolution_prompt({"connector": "CN9", "type": "connector",
                                     "pins": ["1", "4"]})
        assert "CN9" in p and "1, 4" in p and "JSON" in p

    def test_apply_resolution_names_edges(self):
        from wd_netlist.export import apply_resolution
        normalized = {"stats": {}, "connections": [
            {"net": 1, "wire": "BK-1,0", "terminals": ["CN9.4", "CN36.2"]},
            {"net": 2, "wire": None, "terminals": ["CN1.1", "CN2.3"]},
        ]}
        resolution = {
            "CN9": {"4": "WATER VALVE (+) (-) A"},
            "CN36": {"2": "WATER VALVE (+) (-) A"},  # same signal both ends
            "CN1": {"1": "GND"},                      # other end unresolved
        }
        out = apply_resolution(normalized, resolution)
        e0, e1 = out["edges"]
        assert e0["name"] == "WATER VALVE (+) (-) A"           # shared signal
        assert e0["terminals"][0] == {"connector": "CN9", "pin": "4",
                                      "signal": "WATER VALVE (+) (-) A"}
        assert e1["name"] == "GND"                              # single resolved
        assert e1["terminals"][1]["signal"] is None            # CN2.3 unresolved
        assert out["stats"]["edges"] == 2
        assert out["stats"]["edges_named"] == 2

    def test_apply_resolution_distinct_signals_join(self):
        from wd_netlist.export import apply_resolution
        out = apply_resolution(
            {"connections": [{"net": 1, "terminals": ["A.1", "B.2"]}]},
            {"A": {"1": "CAN L"}, "B": {"2": "CAN H"}})
        assert out["edges"][0]["name"] == "CAN L / CAN H"

    def test_build_normalized_groups_and_dedups(self):
        from wd_netlist.export import build_normalized
        segs = [Segment((0, 0), (10, 0))]
        words = [Word("X16", 9, -1, 11, 1), Word("1", 9, -1, 11, 1),
                 Word("BK-2,5", 9, -1, 11, 1), Word("1", 9, -1, 11, 1)]
        nl = build_netlist(segs, words, label_tol=50.0)
        out = build_normalized(nl)
        node = out["nodes"][0]
        assert node["connectors"] == ["X16"]
        assert node["pins"] == ["1"]          # de-duplicated
        assert node["wires"] == ["BK-2,5"]
        assert out["version"] == 1


class TestPaths:
    def test_stem(self):
        from wd_netlist.paths import stem
        assert stem("examples/BBCC07249_WD.pdf") == "BBCC07249_WD"
        assert stem("/a/b/c.PDF") == "c"

    def test_work_and_out_dirs(self):
        from wd_netlist.paths import work_dir, out_dir
        assert work_dir("examples/X.pdf") == "examples/X.work"
        assert out_dir("examples/X.pdf") == "examples/X.out"

    def test_paths_join_names(self):
        from wd_netlist.paths import work_path, out_path
        assert work_path("e/X.pdf", "scene.json", create=False) == "e/X.work/scene.json"
        assert out_path("e/X.pdf", "netlist.json", create=False) == "e/X.out/netlist.json"


class TestSamplesDiff:
    def test_identical_buffers_zero_diff(self):
        a = bytes([10, 20, 30, 40])
        assert samples_diff_fraction(a, a) == 0.0

    def test_all_differ(self):
        a = bytes([0, 0, 0, 0])
        b = bytes([255, 255, 255, 255])
        assert samples_diff_fraction(a, b) == 1.0

    def test_within_tolerance_not_counted(self):
        a = bytes([100, 100])
        b = bytes([110, 100])  # delta 10 <= tol 16
        assert samples_diff_fraction(a, b, tol=16) == 0.0

    def test_length_mismatch_is_max(self):
        assert samples_diff_fraction(bytes([1, 2]), bytes([1, 2, 3])) == 1.0


class TestNetBbox:
    def test_bbox_spans_all_nodes(self):
        net = Net(id=0, nodes={(0.0, 5.0), (10.0, 0.0), (3.0, 8.0)})
        assert net.bbox == (0.0, 0.0, 10.0, 8.0)

    def test_bbox_is_none_when_empty(self):
        assert Net(id=0).bbox is None

    def test_bbox_covers_built_net(self):
        segments = [Segment((0, 0), (10, 0)), Segment((10, 0), (10, 10))]
        net = build_netlist(segments, [], snap_tol=1.0).nets[0]
        minx, miny, maxx, maxy = net.bbox
        assert (minx, miny) == (0.0, 0.0)
        assert maxx >= 10.0 and maxy >= 10.0
