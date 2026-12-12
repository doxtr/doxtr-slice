"""Typed data models for configuration, KB structure, resolution plans, and reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class StructureMode(str, Enum):
    """How extracted documents are arranged in the resulting slice."""

    PRESERVE = "preserve"
    CUSTOM = "custom"


class UnresolvedLinkPolicy(str, Enum):
    """Policy for cross-references pointing outside the extracted slice."""

    PLAIN = "plain"
    EXTERNAL = "external"
    AUTO_INCLUDE = "auto_include"
    WARN = "warn"
    ERROR = "error"


@dataclass(frozen=True)
class IncludeRule:
    """Selection rule matching one document, label, or glob pattern."""

    target: str
    sections: tuple[str, ...] = ()
    exclude_sections: tuple[str, ...] = ()
    include_children: bool | None = None
    include_intro: bool | None = None
    title: str = ""

    def effective_include_children(self) -> bool:
        """Follow child toctrees by default only when selecting whole documents."""
        if self.include_children is not None:
            return self.include_children
        return len(self.sections) == 0


@dataclass(frozen=True)
class ExcludeRule:
    """Subtractive exclusion rule removing a document or specific sections."""

    target: str
    sections: tuple[str, ...] = ()


@dataclass(frozen=True)
class GroupSpec:
    """Virtual Part/Chapter group used in ``structure = 'custom'`` mode."""

    id: str
    title: str
    preface: str = ""
    includes: tuple[IncludeRule, ...] = ()


@dataclass(frozen=True)
class SliceMetadata:
    """Top-level ``[slice]`` metadata and structural defaults."""

    name: str
    title: str = ""
    subtitle: str = ""
    author: str = ""
    version: str = ""
    copyright: str = ""
    structure: StructureMode = StructureMode.PRESERVE
    include_intro: bool = True
    preserve_section_nesting: bool = True
    include_ancestor_body: bool = True
    replace_root_body: bool = True
    copy_source: bool = False
    preface: str = ""


@dataclass(frozen=True)
class LinkPolicyConfig:
    """Policy options under ``[links]``."""

    unresolved: UnresolvedLinkPolicy = UnresolvedLinkPolicy.PLAIN
    base_url: str = ""
    plain_suffix: str = ""
    auto_include_depth: int = 1
    report: bool = True


@dataclass(frozen=True)
class OutputConfig:
    """Output/theming overrides under ``[output]``."""

    html_theme: str = ""
    epub_theme: str = ""
    latex_toplevel_sectioning: str = "auto"
    latex_name: str = ""


@dataclass(frozen=True)
class SliceConfig:
    """Complete validated slice profile parsed from TOML."""

    slice: SliceMetadata
    schema_version: int = 1
    links: LinkPolicyConfig = field(default_factory=LinkPolicyConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    includes: tuple[IncludeRule, ...] = ()
    excludes: tuple[ExcludeRule, ...] = ()
    groups: tuple[GroupSpec, ...] = ()
    source_path: Path | None = None


@dataclass(frozen=True)
class RefEdge:
    """Outgoing cross-reference detected inside a KB document."""

    source_doc: str
    source_section_path: str
    line: int
    reftype: str
    reftarget: str
    explicit_text: str = ""


@dataclass(frozen=True)
class AssetRef:
    """File/asset reference detected inside a KB document."""

    source_doc: str
    source_section_path: str
    line: int
    directive: str
    raw_path: str


@dataclass(frozen=True)
class SectionNode:
    """Hierarchical section parsed from an RST or MyST document."""

    id: str
    slug: str
    title: str
    level: int
    path: str
    labels: tuple[str, ...] = ()
    start_line: int = 1
    end_line: int = 1
    children: tuple[SectionNode, ...] = ()
    assets: tuple[AssetRef, ...] = ()
    outgoing_refs: tuple[RefEdge, ...] = ()


@dataclass(frozen=True)
class DocNode:
    """Indexed source document inside a Sphinx knowledge base."""

    docname: str
    source_path: Path
    title: str
    suffix: str
    toctree_entries: tuple[str, ...] = ()
    sections: tuple[SectionNode, ...] = ()
    labels: tuple[str, ...] = ()
    assets: tuple[AssetRef, ...] = ()
    outgoing_refs: tuple[RefEdge, ...] = ()


@dataclass(frozen=True)
class KBIndex:
    """Structural index of an entire Sphinx/Doxtr knowledge base."""

    srcdir: Path
    root_doc: str
    source_suffixes: tuple[str, ...]
    exclude_patterns: tuple[str, ...]
    docs: dict[str, DocNode]
    label_map: dict[str, tuple[str, str, str]]
    slug_map: dict[str, list[tuple[str, str, str]]]
    toctree_parents: dict[str, list[str]]
    root_order: tuple[str, ...]
    conf_meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DocSliceSpec:
    """Resolved extraction specification for a single kept document."""

    docname: str
    full_doc: bool
    keep_section_paths: tuple[str, ...] = ()
    exclude_section_paths: tuple[str, ...] = ()
    include_intro: bool = True
    preserve_section_nesting: bool = True
    title_override: str = ""
    is_ancestor_only: bool = False
    is_auto_included: bool = False


@dataclass(frozen=True)
class VirtualGroupDoc:
    """Virtual Part/Chapter page synthesized for ``[[group]]`` entries with prefaces."""

    docname: str
    group_id: str
    title: str
    preface: str
    children_docnames: tuple[str, ...]


@dataclass(frozen=True)
class ResolvedPlan:
    """Resolved document set, section rules, TOC layout, and diagnostics."""

    config: SliceConfig
    kept_docs: tuple[str, ...]
    doc_specs: dict[str, DocSliceSpec]
    ancestor_docs: frozenset[str]
    virtual_groups: tuple[VirtualGroupDoc, ...]
    root_toctree_blocks: tuple[tuple[str, tuple[str, ...]], ...]
    auto_included: frozenset[str]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnresolvedRefRecord:
    """Single cross-reference pointing outside the kept slice."""

    source_doc: str
    source_line: int | None
    reftype: str
    reftarget: str
    target_doc: str
    target_title: str
    action: str
    resolved_value: str


@dataclass(frozen=True)
class SliceAudit:
    """Pre-build or post-resolve audit of kept docs, assets, and unresolved links."""

    kept_docs: tuple[str, ...]
    partial_docs: tuple[str, ...]
    auto_included_docs: tuple[str, ...]
    assets: tuple[AssetRef, ...]
    unresolved_refs: tuple[UnresolvedRefRecord, ...]
    warnings: tuple[str, ...] = ()
