"""Standalone Sphinx project exporter (Mode 2) for ``doxtr-slice``."""

from __future__ import annotations

from doxtr_slice.exporter.project_exporter import ExportResult, export_standalone_project
from doxtr_slice.exporter.source_slicer import slice_document_source

__all__ = ["ExportResult", "export_standalone_project", "slice_document_source"]
