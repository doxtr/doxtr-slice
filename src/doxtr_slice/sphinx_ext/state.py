"""Shared runtime build state for the ``doxtr-slice`` Sphinx extension."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from doxtr_slice.models import (
    KBIndex,
    ResolvedPlan,
    SliceConfig,
    UnresolvedRefRecord,
    VirtualGroupDoc,
)


@dataclass
class SliceBuildState:
    """Mutable state attached to the Sphinx application during a sliced build."""

    config: SliceConfig
    kb_index: KBIndex
    plan: ResolvedPlan
    runtime_catalog: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    virtual_group_paths: dict[str, Path] = field(default_factory=dict)
    virtual_groups_by_doc: dict[str, VirtualGroupDoc] = field(default_factory=dict)
    unresolved_refs: list[UnresolvedRefRecord] = field(default_factory=list)
    active_docnames: set[str] = field(default_factory=set)
    pruned_docs_count: int = 0
    pruned_sections_count: int = 0
    fallback_only: bool = False

    def record_target(self, key: str, docname: str, anchor: str, title: str) -> None:
        """Record a section/label target in the runtime lookup catalog."""
        if key and key not in self.runtime_catalog:
            self.runtime_catalog[key] = (docname, anchor, title)
