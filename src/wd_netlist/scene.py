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

    def to_dict(self) -> dict:
        d: dict = {"kind": self.kind}
        if self.points:
            d["points"] = [[round(x, 3), round(y, 3)] for x, y in self.points]
        if self.rect is not None:
            d["rect"] = [round(v, 3) for v in self.rect]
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

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "bbox": [round(v, 3) for v in self.bbox],
            "origin": [round(self.origin[0], 3), round(self.origin[1], 3)],
            "size": round(self.size, 3),
            "font": self.font,
            "color": [round(c, 4) for c in self.color],
        }

    @classmethod
    def from_dict(cls, d: dict) -> TextSpan:
        return cls(
            text=d["text"],
            bbox=tuple(float(v) for v in d["bbox"]),
            origin=(float(d["origin"][0]), float(d["origin"][1])),
            size=float(d["size"]),
            font=d.get("font", ""),
            color=tuple(float(c) for c in d.get("color", (0.0, 0.0, 0.0))),
        )


@dataclass
class Scene:
    """A complete, redrawable description of a single PDF page."""

    width: float
    height: float
    rotation: int = 0
    drawings: list[DrawElement] = field(default_factory=list)
    texts: list[TextSpan] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "version": SCENE_FORMAT_VERSION,
            "width": round(self.width, 3),
            "height": round(self.height, 3),
            "rotation": self.rotation,
            "drawings": [d.to_dict() for d in self.drawings],
            "texts": [t.to_dict() for t in self.texts],
        }

    @classmethod
    def from_dict(cls, d: dict) -> Scene:
        return cls(
            width=float(d["width"]),
            height=float(d["height"]),
            rotation=int(d.get("rotation", 0)),
            drawings=[DrawElement.from_dict(x) for x in d.get("drawings", [])],
            texts=[TextSpan.from_dict(x) for x in d.get("texts", [])],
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
        }
