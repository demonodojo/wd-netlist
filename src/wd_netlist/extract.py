"""Extract vector segments and positioned text from a PDF page using PyMuPDF."""
from __future__ import annotations

from .models import Point, Segment, Word
from .scene import DrawElement, Scene, SceneImage, TextSpan, samples_diff_fraction

DEFAULT_DOT_MAX_SIZE = 6.0  # pt: a junction dot is a small filled blob


def extract_page(pdf_path: str, page_number: int = 0, include_rects: bool = False
                 ) -> tuple[list[Segment], list[Word]]:
    """Return the line segments and text words of a single PDF page.

    ``include_rects`` adds the four edges of every rectangle as segments. It is
    off by default because component boxes/frames are usually decoration, not
    wiring, and merging them over-connects the netlist.
    """
    import fitz  # imported lazily so importing the package never requires PyMuPDF

    doc = fitz.open(pdf_path)
    try:
        page = doc[page_number]
        segments = _extract_segments(page, include_rects=include_rects)
        words = [Word(text=w[4], x0=w[0], y0=w[1], x1=w[2], y1=w[3])
                 for w in page.get_text("words") if w[4].strip()]
        return segments, words
    finally:
        doc.close()


def extract_junctions(pdf_path: str, page_number: int = 0,
                      max_size: float = DEFAULT_DOT_MAX_SIZE) -> list[Point]:
    """Return the centres of junction dots on a page (for junction semantics).

    A junction dot is a small *filled* blob (a connection marker). We collect
    every drawing that has a fill and whose bounding box fits within
    ``max_size`` × ``max_size`` points, and return its centre. These points feed
    ``build_netlist(..., junctions=...)`` so that only real dotted/T junctions
    merge wires, not plain crossings.
    """
    import fitz  # imported lazily so importing the package never requires PyMuPDF

    doc = fitz.open(pdf_path)
    try:
        page = doc[page_number]
        dots: list[Point] = []
        for drawing in page.get_drawings():
            if drawing.get("fill") is None:
                continue
            rect = drawing.get("rect")
            if rect is None:
                continue
            if rect.width <= max_size and rect.height <= max_size:
                dots.append(((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2))
        return dots
    finally:
        doc.close()


def _rgb(color) -> tuple[float, ...] | None:
    if isinstance(color, (list, tuple)):
        return tuple(round(float(c), 4) for c in color)
    return None


def _int_to_rgb(c: int) -> tuple[float, float, float]:
    return (((c >> 16) & 255) / 255.0, ((c >> 8) & 255) / 255.0, (c & 255) / 255.0)


def extract_scene(pdf_path: str, page_number: int = 0) -> Scene:
    """Build a full-fidelity :class:`Scene` from a PDF page.

    Captures every vector drawing item (lines, beziers, rectangles, quads) with
    its stroke/fill style, and every text span with position/size/font/colour —
    everything needed to redraw the page. Coordinates are unrotated (mediabox)
    page space; ``scene.rotation`` records the page rotation so a regenerated
    page can match the original's rendered orientation.
    """
    import fitz  # imported lazily so importing the package never requires PyMuPDF

    doc = fitz.open(pdf_path)
    try:
        return _extract_scene_from_doc(doc, page_number)
    finally:
        doc.close()


def _extract_scene_from_doc(doc, page_number: int) -> Scene:
    """Core scene extraction from an already-open PyMuPDF document."""
    page = doc[page_number]
    mb = page.mediabox
    scene = Scene(width=mb.width, height=mb.height, rotation=page.rotation)

    for path_id, drawing in enumerate(page.get_drawings()):
        width = drawing.get("width")
        color = _rgb(drawing.get("color"))
        fill = _rgb(drawing.get("fill"))
        dashes = drawing.get("dashes")
        closed = bool(drawing.get("closePath", False))
        for item in drawing["items"]:
            kind = item[0]
            el = None
            if kind == "l":
                p1, p2 = item[1], item[2]
                el = DrawElement("l", points=((p1.x, p1.y), (p2.x, p2.y)),
                                 width=width, color=color, fill=fill,
                                 dashes=dashes, closed=closed, path=path_id)
            elif kind == "c":
                pts = tuple((p.x, p.y) for p in item[1:5])
                el = DrawElement("c", points=pts, width=width, color=color,
                                 fill=fill, dashes=dashes, closed=closed, path=path_id)
            elif kind == "re":
                r = item[1]
                el = DrawElement("re", rect=(r.x0, r.y0, r.x1, r.y1),
                                 width=width, color=color, fill=fill,
                                 dashes=dashes, closed=closed, path=path_id)
            elif kind == "qu":
                q = item[1]
                pts = ((q.ul.x, q.ul.y), (q.ur.x, q.ur.y),
                       (q.lr.x, q.lr.y), (q.ll.x, q.ll.y))
                el = DrawElement("qu", points=pts, width=width, color=color,
                                 fill=fill, dashes=dashes, closed=closed, path=path_id)
            if el is not None:
                scene.drawings.append(el)

    text = page.get_text("dict")
    for block in text.get("blocks", []):
        if block.get("type") == 1:  # image block: a placed raster XObject
            img = block.get("image")
            bb = block.get("bbox")
            if img and bb:
                scene.images.append(SceneImage(
                    bbox=(bb[0], bb[1], bb[2], bb[3]),
                    ext=block.get("ext", "png"), data=img))
            continue
        for line in block.get("lines", []):
            ld = line.get("dir", (1.0, 0.0))
            for span in line.get("spans", []):
                s = span.get("text", "")
                if not s.strip():
                    continue
                bbox = span["bbox"]
                origin = span.get("origin", (bbox[0], bbox[3]))
                scene.texts.append(TextSpan(
                    text=s,
                    bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
                    origin=(origin[0], origin[1]),
                    size=float(span.get("size", 0.0)),
                    font=span.get("font", ""),
                    color=_int_to_rgb(int(span.get("color", 0))),
                    dir=(float(ld[0]), float(ld[1])),
                ))
    return scene


def scene_to_doc(scene: Scene, coalesce: bool = False):
    """Rebuild a single-page PDF document from a :class:`Scene` (PyMuPDF doc).

    Draws every primitive into a single ``Shape`` and commits once. Committing
    per-primitive (``page.draw_*``) re-parses the content stream each call and is
    pathologically slow for the ~100k+ elements on a dense schematic.

    Elements that share a ``path`` id (one original PyMuPDF drawing) are drawn into
    the shape and finished **once**, as a single path. This is required for
    fidelity: a filled polygon is stored as several ``"l"`` items plus a fill;
    finishing each line on its own never closes the area, so the fill is lost. By
    finishing per path the enclosed region fills correctly (junction dots, ground
    triangles, solid components, arrowheads). Elements with ``path=None`` (legacy
    scenes) fall back to one finish each. ``coalesce`` is retained for API
    compatibility; path grouping supersedes the old style-run merging.
    """
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=scene.width, height=scene.height)

    # raster images first, as a background layer, so vector wires and text draw
    # on top of the component illustrations (matching the original stacking)
    for im in scene.images:
        if not im.data:
            continue
        try:
            page.insert_image(fitz.Rect(*im.bbox), stream=im.data)
        except Exception:
            continue

    shape = page.new_shape()

    def finish(el) -> None:
        width = el.width if el.width is not None else 1.0
        try:
            # round caps/joins approximate the original strokes and avoid the
            # butt-cap seams that inflate the pixel diff between separate segments
            shape.finish(color=list(el.color) if el.color else None,
                         fill=list(el.fill) if el.fill else None,
                         width=width if width and width > 0 else 0.0,
                         dashes=el.dashes, closePath=el.closed,
                         lineCap=1, lineJoin=1)
        except Exception:
            pass

    def draw(el) -> bool:
        try:
            if el.kind == "l" and len(el.points) >= 2:
                shape.draw_line(el.points[0], el.points[1])
            elif el.kind == "c" and len(el.points) >= 4:
                shape.draw_bezier(el.points[0], el.points[1],
                                  el.points[2], el.points[3])
            elif el.kind == "re" and el.rect is not None:
                shape.draw_rect(fitz.Rect(*el.rect))
            elif el.kind == "qu" and len(el.points) >= 4:
                shape.draw_quad(fitz.Quad(el.points[0], el.points[1],
                                          el.points[3], el.points[2]))
            else:
                return False
            return True
        except Exception:
            # best-effort regeneration: skip elements PyMuPDF rejects, keep going
            return False

    drawings = scene.drawings
    n = len(drawings)
    i = 0
    while i < n:
        head = drawings[i]
        j = i + 1
        if head.path is not None:
            while j < n and drawings[j].path == head.path:
                j += 1
        drew = False
        for k in range(i, j):
            drew = draw(drawings[k]) or drew
        if drew:
            finish(head)  # one finish per path -> fills close correctly
        i = j

    try:
        shape.commit()
    except Exception:
        pass

    _write_texts(page, scene.texts)

    if scene.rotation:
        page.set_rotation(scene.rotation)
    return doc


def _fontname_for(name: str) -> str:
    """Base-14 font abbreviation matching a span's style. The schematic text is
    Helvetica, so the bold/oblique variant is what matters for a close glyph
    match (helv / hebo / heit / hebi)."""
    up = (name or "").lower()
    bold = "bold" in up
    ital = "italic" in up or "oblique" in up
    return "hebi" if (bold and ital) else "hebo" if bold else "heit" if ital else "helv"


def _rotate_for_dir(d) -> int:
    """Map a text writing direction (unit vector) to the ``page.insert_text``
    ``rotate`` angle (degrees CCW) that reproduces it. ``insert_text`` rotates
    counter to the way the writing direction is measured, so the angle is the
    *negation* of the direction's angle. On a 90°-rotated page most text has
    ``dir=(0,-1)`` -> 90°, which renders upright once the page rotation applies
    (verified against the original title block)."""
    import math
    deg = round(-math.degrees(math.atan2(d[1], d[0]))) % 360
    return min((0, 90, 180, 270), key=lambda r: abs(((r - deg + 180) % 360) - 180))


def _write_texts(page, texts) -> None:
    """Render every text span with ``page.insert_text``, rotated to match its
    writing direction.

    Earlier code wrote all text horizontally with a single TextWriter, which on
    these 90°-rotated pages came out sideways (the page rotation then turned the
    horizontally-written text 90° off). ``insert_text`` takes the writing
    direction as a ``rotate`` angle and reproduces the original orientation
    exactly; for the worst-case page (~2k spans) it costs only a few seconds,
    which is fine for a diagnostic/regeneration utility.
    """
    if not texts:
        return
    for t in texts:
        try:
            page.insert_text(t.origin, t.text,
                             fontname=_fontname_for(t.font),
                             fontsize=t.size or 8.0,
                             rotate=_rotate_for_dir(t.dir),
                             color=list(t.color))
        except Exception:
            # best-effort: skip spans PyMuPDF rejects (e.g. unencodable glyphs)
            continue


def render_scene(scene: Scene, out_path: str = "scene.png", dpi: float = 150.0,
                 clip: tuple[float, float, float, float] | None = None
                 ) -> tuple[int, int]:
    """Regenerate a Scene to a PDF and rasterize it to an image.

    ``clip`` is an optional ``(x0, y0, x1, y1)`` crop in the same unrotated page
    space :func:`extract_page`/:func:`extract_scene` report; it is mapped through
    the regenerated page's rotation, mirroring :func:`render_page`.
    """
    import fitz

    doc = scene_to_doc(scene)
    try:
        page = doc[0]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        rect = None
        if clip is not None:
            rect = fitz.Rect(*clip) * page.rotation_matrix
            rect.normalize()
        pix = page.get_pixmap(matrix=mat, clip=rect)
        pix.save(out_path)
        return pix.width, pix.height
    finally:
        doc.close()


def roundtrip(pdf_path: str, page_number: int = 0, dpi: float = 50.0,
              diff_stride: int = 1) -> dict:
    """Run the round-trip harness: original → scene → regenerated, and report.

    Renders the original page and a page regenerated from its extracted Scene at
    the same resolution, computes the pixel-difference fraction, and re-extracts a
    Scene from the regenerated artifact to measure idempotence (the regenerated
    scene should match the original). Lower ``image_diff`` and matching scene
    stats mean the extraction captures the page faithfully.
    """
    import fitz

    doc = fitz.open(pdf_path)
    try:
        page = doc[page_number]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        orig_pix = page.get_pixmap(matrix=mat, alpha=False)
        orig_samples = orig_pix.samples
    finally:
        doc.close()

    scene = extract_scene(pdf_path, page_number)
    regen_doc = scene_to_doc(scene)
    try:
        rpage = regen_doc[0]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        regen_pix = rpage.get_pixmap(matrix=mat, alpha=False)
        regen_samples = regen_pix.samples
        regen_bytes = regen_doc.tobytes()
    finally:
        regen_doc.close()

    same_dims = (orig_pix.width, orig_pix.height) == (regen_pix.width, regen_pix.height)
    image_diff = samples_diff_fraction(orig_samples, regen_samples, stride=diff_stride)

    # vector-only fidelity: regenerate without text (font substitution otherwise
    # dominates the pixel diff and masks how well the geometry is reproduced)
    notext = Scene(width=scene.width, height=scene.height, rotation=scene.rotation,
                   drawings=scene.drawings, texts=[])
    nt_doc = scene_to_doc(notext)
    try:
        nt_pix = nt_doc[0].get_pixmap(matrix=mat, alpha=False)
        vector_diff = samples_diff_fraction(orig_samples, nt_pix.samples, stride=diff_stride)
    finally:
        nt_doc.close()

    # idempotence: extract a scene from the regenerated PDF and compare
    regen_doc2 = fitz.open(stream=regen_bytes, filetype="pdf")
    try:
        scene2 = _extract_scene_from_doc(regen_doc2, 0)
    finally:
        regen_doc2.close()

    # connectivity idempotence: the netlist must survive the round-trip even if
    # PyMuPDF re-decomposes paths (exact item counts are too brittle to compare)
    net1 = _scene_netlist_stats(scene)
    net2 = _scene_netlist_stats(scene2)

    s1, s2 = scene.stats(), scene2.stats()
    return {
        "dpi": dpi,
        "same_dims": same_dims,
        "orig_dims": [orig_pix.width, orig_pix.height],
        "regen_dims": [regen_pix.width, regen_pix.height],
        "image_diff": round(image_diff, 5),
        "vector_diff": round(vector_diff, 5),
        "scene": s1,
        "scene_roundtrip": s2,
        "netlist": net1,
        "netlist_roundtrip": net2,
        "idempotent_nets": net1["nets"] == net2["nets"],
        "idempotent_texts": s1["texts"] == s2["texts"],
    }


def _scene_netlist_stats(scene: Scene) -> dict:
    """Build a netlist from a scene's line segments and return its key stats."""
    from .models import Segment
    from .netlist import build_netlist

    segs = [Segment(el.points[0], el.points[1])
            for el in scene.drawings if el.kind == "l" and len(el.points) >= 2]
    nl = build_netlist(segs, [])
    st = nl.stats()
    return {"segments": len(segs), "nets": st["nets"],
            "largest_net_nodes": st["largest_net_nodes"]}


def render_clips(pdf_path: str, page_number: int, clips: list[tuple],
                 dpi: float = 200.0) -> list[tuple[int, int] | None]:
    """Render many clipped crops from one page, opening the document once.

    ``clips`` is a list of ``(out_path, (x0, y0, x1, y1))`` in unrotated page
    points (rotation is mapped internally, as in :func:`render_page`). Returns a
    per-clip ``(w, h)`` or ``None`` if that crop failed. Opening the PDF once
    avoids re-parsing the (large) drawing list per crop.
    """
    import fitz

    doc = fitz.open(pdf_path)
    results: list[tuple[int, int] | None] = []
    try:
        page = doc[page_number]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        for out_path, clip in clips:
            try:
                rect = fitz.Rect(*clip) * page.rotation_matrix
                rect.normalize()
                pix = page.get_pixmap(matrix=mat, clip=rect, alpha=False)
                pix.save(out_path)
                results.append((pix.width, pix.height))
            except Exception:
                results.append(None)
        return results
    finally:
        doc.close()


def render_page(pdf_path: str, page_number: int = 0, out_path: str = "page.png",
                dpi: float = 200.0,
                clip: tuple[float, float, float, float] | None = None
                ) -> tuple[int, int]:
    """Render a PDF page (or a clipped region of it) to a raster image.

    ``dpi`` controls resolution; the rendering matrix is ``dpi/72`` so 72 dpi is
    1:1 with PDF points. ``clip`` is a ``(x0, y0, x1, y1)`` box used to crop around
    a region of interest (e.g. a single net's ``bbox``), expressed in the same
    coordinate space that :func:`extract_page` reports — i.e. the *unrotated*
    page (mediabox) space. On rotated pages that space differs from the rendered
    display space, so the clip is mapped through the page rotation matrix here.
    Returns the ``(width, height)`` of the written image in pixels.
    """
    import fitz  # imported lazily so importing the package never requires PyMuPDF

    doc = fitz.open(pdf_path)
    try:
        page = doc[page_number]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        rect = None
        if clip is not None:
            # extract_page coordinates are unrotated; get_pixmap's clip is in the
            # rotated display space. rotation_matrix is the identity when the page
            # is not rotated, so this is a no-op in the common case.
            rect = (fitz.Rect(*clip) * page.rotation_matrix)
            rect.normalize()
        pix = page.get_pixmap(matrix=mat, clip=rect)
        pix.save(out_path)
        return pix.width, pix.height
    finally:
        doc.close()


def render_subgraph(positions: dict[str, tuple[float, float]],
                    sub_std,
                    out_path: str,
                    hop_by_ref: dict[str, int] | None = None,
                    start_ref: str | None = None,
                    dpi: float = 150.0,
                    margin: float = 30.0) -> tuple[int, int]:
    """Render a component neighborhood subgraph to a PNG image.

    ``positions`` maps component refs to PDF-point coordinates (typically from
    :func:`wd_netlist.subgraph.layout_positions`).  ``sub_std`` is a filtered
    :class:`StandardNetlist`.  Nodes are drawn at those positions; edges follow
    the nets between components.  Returns ``(width, height)`` in pixels.
    """
    import fitz  # imported lazily so importing the package never requires PyMuPDF

    if not positions:
        doc = fitz.open()
        page = doc.new_page(width=200, height=200)
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        pix = page.get_pixmap(matrix=mat, alpha=False)
        pix.save(out_path)
        doc.close()
        return pix.width, pix.height

    xs = [p[0] for p in positions.values()]
    ys = [p[1] for p in positions.values()]
    x0, y0 = min(xs) - margin, min(ys) - margin
    x1, y1 = max(xs) + margin, max(ys) + margin
    page_w = max(x1 - x0, 50.0)
    page_h = max(y1 - y0, 50.0)

    def to_page(x: float, y: float) -> tuple[float, float]:
        return x - x0, y - y0

    doc = fitz.open()
    page = doc.new_page(width=page_w, height=page_h)

    comp_by_ref = sub_std.component_by_ref()
    seen_edges: set[tuple[str, str, int]] = set()
    for net in sub_std.nets:
        refs = list(dict.fromkeys(c for c, _ in net.terminals))
        if len(refs) < 2:
            continue
        parts = []
        if net.wire:
            parts.append(net.wire)
        if net.signal:
            parts.append(net.signal)
        elif net.name:
            parts.append(net.name)
        elabel = " / ".join(parts) if parts else f"net{net.id}"
        for i, a in enumerate(refs):
            if a not in positions:
                continue
            for b in refs[i + 1:]:
                if b not in positions:
                    continue
                key = (min(a, b), max(a, b), net.id)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                ax, ay = to_page(*positions[a])
                bx, by = to_page(*positions[b])
                page.draw_line((ax, ay), (bx, by), color=(0.2, 0.2, 0.2), width=1.0)
                mx, my = (ax + bx) / 2, (ay + by) / 2
                page.insert_text((mx, my - 2), elabel, fontsize=6, color=(0.3, 0.3, 0.3))

    for ref, (x, y) in positions.items():
        px, py = to_page(x, y)
        comp = comp_by_ref.get(ref)
        kind = comp.kind if comp else "connector"
        if hop_by_ref is not None:
            if start_ref and ref == start_ref:
                fill = (0.68, 0.85, 0.95)
            elif hop_by_ref.get(ref, 99) == 0:
                fill = (0.68, 0.85, 0.95)
            elif hop_by_ref.get(ref) == 1:
                fill = (1.0, 1.0, 0.7)
            else:
                fill = (0.95, 0.95, 0.95)
        else:
            fill = (0.9, 0.9, 0.9)

        half = 14.0
        if kind == "relay":
            pts = [(px, py - half), (px + half, py), (px, py + half), (px - half, py)]
            page.draw_polyline(pts + [pts[0]], color=(0, 0, 0), fill=fill, width=0.8)
        elif kind == "fuse":
            pts = [(px, py - half), (px + half, py + half), (px - half, py + half)]
            page.draw_polyline(pts + [pts[0]], color=(0, 0, 0), fill=fill, width=0.8)
        elif kind == "pseudo":
            page.draw_circle((px, py), half, color=(0, 0, 0), fill=fill, width=0.8)
        else:
            page.draw_rect(fitz.Rect(px - half, py - half, px + half, py + half),
                           color=(0, 0, 0), fill=fill, width=0.8)
        page.insert_text((px - half + 2, py + 3), ref, fontsize=7, color=(0, 0, 0))

    mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    pix.save(out_path)
    doc.close()
    return pix.width, pix.height


def _extract_segments(page, include_rects: bool) -> list[Segment]:
    segments: list[Segment] = []
    for drawing in page.get_drawings():
        width = drawing.get("width")
        color = drawing.get("color")
        if isinstance(color, (list, tuple)):
            color = tuple(round(float(c), 3) for c in color)
        else:
            color = None
        for item in drawing["items"]:
            kind = item[0]
            if kind == "l":
                p1, p2 = item[1], item[2]
                segments.append(Segment((p1.x, p1.y), (p2.x, p2.y), width, color))
            elif kind == "re" and include_rects:
                r = item[1]
                corners = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
                for i in range(4):
                    segments.append(Segment(corners[i], corners[(i + 1) % 4], width, color))
            # bezier curves ("c") are ignored in this version
    return segments
