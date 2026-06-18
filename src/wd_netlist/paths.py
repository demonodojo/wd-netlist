"""Output-path convention: keep source dirs holding only the input PDFs.

For an input ``<dir>/<stem>.pdf`` artifacts are organized as:
- intermediate / scratch files  -> ``<dir>/<stem>.work/``
- final results / deliverables   -> ``<dir>/<stem>.out/``

So ``examples/`` (or any input folder) stays clean — only the example PDFs — and
everything produced for a given PDF is grouped under two sibling folders named
after it. Pure path helpers (no I/O beyond optional mkdir) so they are testable.
"""
from __future__ import annotations

import os

WORK_SUFFIX = ".work"  # intermediate / scratch artifacts
OUT_SUFFIX = ".out"    # final results / deliverables


def stem(pdf_path: str) -> str:
    """The PDF's base name without directory or extension."""
    return os.path.splitext(os.path.basename(pdf_path))[0]


def _sibling(pdf_path: str, suffix: str) -> str:
    return os.path.join(os.path.dirname(pdf_path), stem(pdf_path) + suffix)


def work_dir(pdf_path: str, create: bool = False) -> str:
    """Directory for intermediate artifacts of ``pdf_path`` (``<stem>.work``)."""
    d = _sibling(pdf_path, WORK_SUFFIX)
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def out_dir(pdf_path: str, create: bool = False) -> str:
    """Directory for final results of ``pdf_path`` (``<stem>.out``)."""
    d = _sibling(pdf_path, OUT_SUFFIX)
    if create:
        os.makedirs(d, exist_ok=True)
    return d


def work_path(pdf_path: str, name: str, create: bool = True) -> str:
    """Path to an intermediate artifact ``name`` under the work dir."""
    return os.path.join(work_dir(pdf_path, create=create), name)


def out_path(pdf_path: str, name: str, create: bool = True) -> str:
    """Path to a final result ``name`` under the out dir."""
    return os.path.join(out_dir(pdf_path, create=create), name)
