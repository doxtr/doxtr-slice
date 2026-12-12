"""Tests for TOML slice configuration parsing, validation, serialization, and discovery."""

from __future__ import annotations

from pathlib import Path

import pytest

from doxtr_slice.config import (
    config_to_toml_string,
    discover_slice_config,
    list_slice_configs,
    load_slice_config,
    save_slice_config,
)
from doxtr_slice.exceptions import SliceConfigError
from doxtr_slice.models import (
    ExcludeRule,
    GroupSpec,
    IncludeRule,
    LinkPolicyConfig,
    OutputConfig,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
)


def test_config_round_trip(tmp_path: Path) -> None:
    cfg = SliceConfig(
        schema_version=1,
        slice=SliceMetadata(
            name="mpls-primer",
            title="MPLS Primer",
            subtitle="Curated Excerpt",
            author="Jens Frey",
            version="1.2.0",
            structure=StructureMode.CUSTOM,
            include_intro=True,
            preface="Welcome!",
        ),
        links=LinkPolicyConfig(
            unresolved=UnresolvedLinkPolicy.EXTERNAL,
            base_url="https://kb.example.org",
            auto_include_depth=2,
            report=True,
        ),
        output=OutputConfig(
            html_theme="doxtr_atlas",
            latex_toplevel_sectioning="part",
            latex_name="mpls",
        ),
        includes=(
            IncludeRule(target="software-dev/intro-programming", include_children=True),
            IncludeRule(
                target="networking/intro-networking",
                sections=("tcp", "udp"),
                include_intro=False,
            ),
        ),
        excludes=(
            ExcludeRule(target="software-dev/intro-programming", sections=("internal-notes",)),
        ),
        groups=(
            GroupSpec(
                id="routing",
                title="Routing",
                preface="Routing essentials.",
                includes=(IncludeRule(target="networking/routing/intro-mpls"),),
            ),
        ),
    )

    out = save_slice_config(cfg, tmp_path / "slices" / "mpls-primer.toml")
    reloaded = load_slice_config(out)

    assert reloaded.slice.name == "mpls-primer"
    assert reloaded.slice.title == "MPLS Primer"
    assert reloaded.slice.structure == StructureMode.CUSTOM
    assert reloaded.links.unresolved == UnresolvedLinkPolicy.EXTERNAL
    assert reloaded.links.base_url == "https://kb.example.org"
    assert reloaded.output.latex_name == "mpls"
    assert len(reloaded.includes) == 2
    assert reloaded.includes[1].sections == ("tcp", "udp")
    assert reloaded.includes[1].include_intro is False
    assert len(reloaded.excludes) == 1
    assert len(reloaded.groups) == 1
    assert reloaded.groups[0].id == "routing"
    assert "mpls-primer" in config_to_toml_string(reloaded)


@pytest.mark.parametrize(
    "toml_text,match",
    [
        ("schema_version = 2\n[[include]]\ntarget = 'a'\n", "schema_version"),
        ("[slice]\nname = 'bad name!'\n[[include]]\ntarget = 'a'\n", "slice.name"),
        ("[slice]\nstructure = 'weird'\n[[include]]\ntarget = 'a'\n", "slice.structure"),
        ("[links]\nunresolved = 'bogus'\n[[include]]\ntarget = 'a'\n", "links.unresolved"),
        ("[links]\nunresolved = 'external'\n[[include]]\ntarget = 'a'\n", "links.base_url"),
        ("[links]\nauto_include_depth = -1\n[[include]]\ntarget = 'a'\n", "auto_include_depth"),
        (
            "[output]\nlatex_toplevel_sectioning = 'book'\n[[include]]\ntarget = 'a'\n",
            "latex_toplevel_sectioning",
        ),
        ("[slice]\nname = 'empty'\n", "at least one"),
        (
            """[[group]]
id = 'g1'
title = 'One'
[[group.include]]
target = 'a'
[[group]]
id = 'g1'
title = 'Dup'
[[group.include]]
target = 'b'
""",
            "Duplicate",
        ),
    ],
)
def test_config_validation_errors(tmp_path: Path, toml_text: str, match: str) -> None:
    p = tmp_path / "bad.toml"
    p.write_text(toml_text, encoding="utf-8")
    with pytest.raises(SliceConfigError, match=match):
        load_slice_config(p)


def test_discover_and_list_configs(tmp_path: Path) -> None:
    slices_dir = tmp_path / "slices"
    slices_dir.mkdir()
    (slices_dir / "alpha.toml").write_text("[[include]]\ntarget = 'a'\n", encoding="utf-8")
    (slices_dir / "beta.toml").write_text("[[include]]\ntarget = 'b'\n", encoding="utf-8")

    found_by_name = discover_slice_config("alpha", tmp_path)
    assert found_by_name == (slices_dir / "alpha.toml").resolve()

    found_by_rel = discover_slice_config("slices/beta.toml", tmp_path)
    assert found_by_rel == (slices_dir / "beta.toml").resolve()

    listed = list_slice_configs(tmp_path)
    assert [p.name for p in listed] == ["alpha.toml", "beta.toml"]

    with pytest.raises(SliceConfigError, match="not found"):
        discover_slice_config("missing", tmp_path)
