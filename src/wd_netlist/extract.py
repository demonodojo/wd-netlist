"""Extract vector segments and positioned text from a PDF page using PyMuPDF."""
from __future__ import annotations

from .models import Point, Segment, Word
from .scene import DrawElement, Scene, TextSpan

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
