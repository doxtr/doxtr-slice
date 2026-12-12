"""Custom exception hierarchy for ``doxtr-slice``."""

from __future__ import annotations

from sphinx.errors import SphinxError


class SliceError(SphinxError):
    """Base exception for all doxtr-slice errors."""

    category = "doxtr-slice error"
    exit_code: int = 1


class SliceConfigError(SliceError):
    """Raised when slice TOML configuration is missing, malformed, or invalid."""

    category = "doxtr-slice configuration error"
    exit_code: int = 2


class SliceResolutionError(SliceError):
    """Raised when a slice target, section selector, or hierarchy rule cannot be resolved."""

    category = "doxtr-slice resolution error"
    exit_code: int = 1


class SliceLinkError(SliceError):
    """Raised when ``links.unresolved = 'error'`` encounters excluded/unresolved links."""

    category = "doxtr-slice link policy error"
    exit_code: int = 1


class SliceExportError(SliceError):
    """Raised when standalone source export fails."""

    category = "doxtr-slice export error"
    exit_code: int = 1
