"""Command-line and Textual TUI package for ``doxtr-slice``."""

from __future__ import annotations

__all__ = ["main"]


def main() -> None:
    """Invoke the ``doxtr-slice`` CLI entry point."""
    from doxtr_slice.cli.main import main as _main

    _main()
