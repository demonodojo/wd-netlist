"""Full-fidelity scene model: everything needed to redraw a PDF page.

The scene is the "File 2" of the round-trip harness — a positional/style dump of
every vector element and text span on a page. Paired with the netlist ("File 1"),
it should be enough to regenerate an image that matches the original, and
re-extracting a scene from that regenerated artifact should yield the same scene
(idempotence / fixpoint). Gaps between original and regenerated reveal what the
extractor still drops (curves, fills, text styling).

This module is pure data + (de)serialization so it is testable without a PDF.
PyMuPDF I/O (building a Scene from a page, rendering a Scene to an image) lives in
``extract.py``.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import Point

SCENE_FORMAT_VERSION = 1


@dataclass(frozen=True)
class DrawElement:
    """One vector drawing primitive with its stroke/fill style.

    ``kind`` mirrors PyMuPDF item kinds: ``"l"`` (line: 2 points), ``"c"`` (cubic
    bezier: 4 points), ``"re"`` (rectangle: use ``rect``), ``"qu"`` (quad: 4
    points). ``color`` is the stroke RGB (0-1 floats) or ``None``; ``fill`` is the
    fill RGB or ``None``. ``dashes`` is the PDF dash spec string (e.g. ``"[] 0"``).
    """

    kind: str
    points: tuple[Point, ...] = ()
    rect: tuple[float, float, float, float] | None = None
    width: float | None = None
    color: tuple[float, ...] | None = None
    fill: tuple[float, ...] | None = None
    dashes: str | None = None
    closed: bool = False
    path: int | None = None

    def to_dict(self) -> dict:
        d: dict = {"kind": self.kind}
        if self.points:
            d["points"] = [[round(x, 4), round(y, 4)] for x, y in self.points]
        if self.rect is not None:
            d["rect"] = [round(v, 4) for v in self.rect]
        if self.width is not None:
            d["width"] = round(self.width, 4)
        if self.color is not None:
            d["color"] = [round(c, 4) for c in self.color]
        if self.fill is not None:
            d["fill"] = [round(c, 4) for c in self.fill]
        if self.dashes:
            d["dashes"] = self.dashes
        if self.closed:
            d["closed"] = True
        if self.path is not None:
            d["path"] = self.path
        return d

    @classmethod
    def from_dict(cls, d: dict) -> DrawElement:
        return cls(
            kind=d["kind"],
            points=tuple((float(x), float(y)) for x, y in d.get("points", [])),
            rect=tuple(float(v) for v in d["rect"]) if d.get("rect") is not None else None,
            width=float(d["width"]) if d.get("width") is not None else None,
            color=tuple(float(c) for c in d["color"]) if d.get("color") is not None else None,
            fill=tuple(float(c) for c in d["fill"]) if d.get("fill") is not None else None,
            dashes=d.get("dashes"),
            closed=bool(d.get("closed", False)),
            path=int(d["path"]) if d.get("path") is not None else None,
        )


@dataclass(frozen=True)
class TextSpan:
    """A run of text with position and style."""

    text: str
    bbox: tuple[float, float, float, float]
    origin: Point
    size: float
    font: str = ""
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    # writing direction (unit vector) in unrotated page space. On a rotated page
    # the text runs at an angle here (e.g. (0,-1) on a 90°-rotated page), so it
    # must be redrawn along this direction — not horizontally — to match.
    dir: tuple[float, float] = (1.0, 0.0)

    def to_dict(self) -> dict:
        d: dict = {
            "text": self.text,
            "bbox": [round(v, 3) for v in self.bbox],
            "origin": [round(self.origin[0], 3), round(self.origin[1], 3)],
            "size": round(self.size, 3),
            "font": self.font,
            "color": [round(c, 4) for c in self.color],
        }
        if self.dir != (1.0, 0.0):
            d["dir"] = [round(self.dir[0], 4), round(self.dir[1], 4)]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> TextSpan:
        dr = d.get("dir", (1.0, 0.0))
        return cls(
            text=d["text"],
            bbox=tuple(float(v) for v in d["bbox"]),
            origin=(float(d["origin"][0]), float(d["origin"][1])),
            size=float(d["size"]),
            font=d.get("font", ""),
            color=tuple(float(c) for c in d.get("color", (0.0, 0.0, 0.0))),
            dir=(float(dr[0]), float(dr[1])),
        )


@dataclass(frozen=True)
class SceneImage:
    """A raster image placed on the page (component illustrations, logos, photos).

    These are embedded XObjects, not vector paths, so they are invisible to the
    drawing/text capture; without them a regenerated page drops every photo-style
    component. ``bbox`` is the placement rectangle in unrotated page space;
    ``data`` is the encoded image bytes (``ext`` e.g. ``"jpeg"``/``"png"``).
    """

    bbox: tuple[float, float, float, float]
    ext: str = "png"
    data: bytes = b""

    def to_dict(self) -> dict:
        import base64
        return {
            "bbox": [round(v, 3) for v in self.bbox],
            "ext": self.ext,
            "data": base64.b64encode(self.data).decode("ascii"),
        }

    @classmethod
    def from_dict(cls, d: dict) -> SceneImage:
        import base64
        raw = d.get("data") or ""
        return cls(
            bbox=tuple(float(v) for v in d["bbox"]),
            ext=d.get("ext", "png"),
            data=base64.b64decode(raw) if raw else b"",
        )


@dataclass
class Scene:
    """A complete, redrawable description of a single PDF page."""

    width: float
    height: float
    rotation: int = 0
    drawings: list[DrawElement] = field(default_factory=list)
    texts: list[TextSpan] = field(default_factory=list)
    images: list[SceneImage] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {
            "version": SCENE_FORMAT_VERSION,
            "width": round(self.width, 3),
            "height": round(self.height, 3),
            "rotation": self.rotation,
            "drawings": [dr.to_dict() for dr in self.drawings],
            "texts": [t.to_dict() for t in self.texts],
        }
        if self.images:
            d["images"] = [im.to_dict() for im in self.images]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Scene:
        return cls(
            width=float(d["width"]),
            height=float(d["height"]),
            rotation=int(d.get("rotation", 0)),
            drawings=[DrawElement.from_dict(x) for x in d.get("drawings", [])],
            texts=[TextSpan.from_dict(x) for x in d.get("texts", [])],
            images=[SceneImage.from_dict(x) for x in d.get("images", [])],
        )

    def stats(self) -> dict:
        kinds: dict = {}
        for dr in self.drawings:
            kinds[dr.kind] = kinds.get(dr.kind, 0) + 1
        return {
            "drawings": len(self.drawings),
            "drawing_kinds": kinds,
            "fills": sum(1 for dr in self.drawings if dr.fill is not None),
            "texts": len(self.texts),
            "images": len(self.images),
        }


def samples_diff_fraction(a: bytes, b: bytes, tol: int = 16, stride: int = 1) -> float:
    """Fraction of (strided) byte samples differing by more than ``tol``.

    Operates on two equal-length raw pixel buffers (e.g. PyMuPDF ``pix.samples``).
    Returns 1.0 if the buffers differ in length (incomparable). Pure function so
    the image-comparison metric is testable without rendering a PDF.
    """
    if len(a) != len(b):
        return 1.0
    if not a:
        return 0.0
    n = 0
    diff = 0
    for i in range(0, len(a), stride):
        n += 1
        delta = a[i] - b[i]
        if delta > tol or -delta > tol:
            diff += 1
    return diff / n if n else 0.0
