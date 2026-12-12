"""Interactive Textual TUI package for ``doxtr-slice``."""

from __future__ import annotations

import importlib.util

TEXTUAL_AVAILABLE: bool = importlib.util.find_spec("textual") is not None

__all__ = ["TEXTUAL_AVAILABLE"]
