"""Tests for slice resolution, section matching, dependency closure, and auditing."""

from __future__ import annotations

from pathlib import Path

import pytest

from doxtr_slice.exceptions import SliceResolutionError
from doxtr_slice.models import (
    ExcludeRule,
    GroupSpec,
    IncludeRule,
    LinkPolicyConfig,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
)
from doxtr_slice.resolver import audit_slice_plan, resolve_slice_plan
from doxtr_slice.scanner import scan_kb


def test_resolve_custom_partial_sections_and_audit(kb_project: Path) -> None:
    index = scan_kb(kb_project / "source")
    cfg = SliceConfig(
        slice=SliceMetadata(name="custom-net", structure=StructureMode.CUSTOM),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.PLAIN),
        includes=(
            IncludeRule(
                target="software-dev/intro-programming", exclude_sections=("internal-notes",)
            ),
            IncludeRule(target="networking/routing/intro-mpls"),
            IncludeRule(target="networking/intro-networking", sections=("tcp", "udp")),
        ),
    )

    plan = resolve_slice_plan(cfg, index)
    assert plan.kept_docs == (
        "software-dev/intro-programming",
        "networking/routing/intro-mpls",
        "networking/intro-networking",
    )
    net_spec = plan.doc_specs["networking/intro-networking"]
    assert not net_spec.full_doc
    assert "introduction-to-networking/transport-layer/tcp" in net_spec.keep_section_paths
    assert "introduction-to-networking/transport-layer/udp" in net_spec.keep_section_paths

    audit = audit_slice_plan(plan, index)
    asset_paths = {a.raw_path for a in audit.assets}
    assert "./img_tcp.png" in asset_paths
    assert "data/ports.csv" in asset_paths
    assert "./img_osi_excluded.png" not in asset_paths
    # Check unresolved ref to bgp-guide and osi-model detected
    targets = {r.reftarget for r in audit.unresolved_refs}
    assert "bgp-guide" in targets
    assert "osi-model" in targets


def test_resolve_preserve_mode_builds_ancestors(kb_project: Path) -> None:
    index = scan_kb(kb_project / "source")
    cfg = SliceConfig(
        slice=SliceMetadata(name="pres", structure=StructureMode.PRESERVE),
        includes=(IncludeRule(target="networking/routing/intro-mpls"),),
    )
    plan = resolve_slice_plan(cfg, index)
    assert "networking/index" in plan.ancestor_docs
    assert "networking/routing/index" in plan.ancestor_docs
    assert plan.doc_specs["networking/index"].is_ancestor_only is True
    assert plan.kept_docs == (
        "networking/index",
        "networking/routing/index",
        "networking/routing/intro-mpls",
    )


def test_resolve_auto_include_closure(kb_project: Path) -> None:
    index = scan_kb(kb_project / "source")
    cfg = SliceConfig(
        slice=SliceMetadata(name="auto-inc", structure=StructureMode.CUSTOM),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.AUTO_INCLUDE, auto_include_depth=1),
        includes=(IncludeRule(target="networking/routing/intro-mpls"),),
        excludes=(ExcludeRule(target="networking/intro-networking"),),
    )
    plan = resolve_slice_plan(cfg, index)
    # bgp is linked from intro-mpls, so auto_include adds it; intro-networking is explicitly excluded!
    assert "networking/routing/bgp" in plan.auto_included
    assert "networking/routing/bgp" in plan.kept_docs
    assert "networking/intro-networking" not in plan.kept_docs


def test_resolve_ref_target_and_groups(kb_project: Path) -> None:
    index = scan_kb(kb_project / "source")
    cfg = SliceConfig(
        slice=SliceMetadata(name="grouped", structure=StructureMode.CUSTOM),
        groups=(
            GroupSpec(
                id="routing-part",
                title="Routing Part",
                preface="Group intro.",
                includes=(IncludeRule(target="ref:tcp-sec"),),
            ),
            GroupSpec(
                id="plain-part",
                title="Plain Part",
                includes=(IncludeRule(target="software-dev/*"),),
            ),
        ),
    )
    plan = resolve_slice_plan(cfg, index)
    assert len(plan.virtual_groups) == 1
    assert plan.virtual_groups[0].docname == "_slice_groups/routing-part"
    assert "networking/intro-networking" in plan.kept_docs
    assert "software-dev/intro-programming" in plan.kept_docs
    assert (
        "Plain Part",
        ("software-dev/index", "software-dev/intro-programming", "software-dev/advanced-compilers"),
    ) in plan.root_toctree_blocks


def test_resolve_errors_on_missing_doc_or_section(kb_project: Path) -> None:
    index = scan_kb(kb_project / "source")
    bad_doc_cfg = SliceConfig(
        slice=SliceMetadata(name="bad"),
        includes=(IncludeRule(target="networking/nonexistent"),),
    )
    with pytest.raises(SliceResolutionError, match="Unknown document target"):
        resolve_slice_plan(bad_doc_cfg, index)

    bad_sec_cfg = SliceConfig(
        slice=SliceMetadata(name="bad2"),
        includes=(IncludeRule(target="networking/intro-networking", sections=("does-not-exist",)),),
    )
    with pytest.raises(SliceResolutionError, match="not found"):
        resolve_slice_plan(bad_sec_cfg, index)
