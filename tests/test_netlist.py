from wd_netlist.geometry import SpatialGrid, UnionFind, snap
from wd_netlist.models import Net, Segment, Word
from wd_netlist.netlist import build_netlist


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
