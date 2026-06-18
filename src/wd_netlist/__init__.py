"""wd_netlist: reconstruct connectivity from vector wiring-diagram PDFs."""
from .extract import (
    extract_junctions,
    extract_page,
    extract_scene,
    render_page,
    render_scene,
    roundtrip,
    scene_to_doc,
)
from .models import Net, Netlist, Segment, Word
from .netlist import build_netlist
from .scene import DrawElement, Scene, TextSpan

__all__ = [
    "extract_page",
    "extract_junctions",
    "extract_scene",
    "render_page",
    "render_scene",
    "roundtrip",
    "scene_to_doc",
    "Scene",
    "DrawElement",
    "TextSpan",
    "build_netlist",
    "Segment",
    "Word",
    "Net",
    "Netlist",
]

__version__ = "0.1.0"
