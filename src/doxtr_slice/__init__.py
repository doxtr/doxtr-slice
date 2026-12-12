"""doxtr-slice: Curated Sphinx/Doxtr documentation slicer."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sphinx.application import Sphinx

__version__ = "0.1.0"

__all__ = ["__version__", "setup"]


def setup(app: Sphinx) -> dict[str, Any]:
    """Register the doxtr-slice Sphinx extension."""
    from doxtr_slice.sphinx_ext import setup as ext_setup

    return ext_setup(app)
