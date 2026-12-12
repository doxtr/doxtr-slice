"""Tests for Mode 2 standalone source project export (RST + MyST + assets + runnable build)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sphinx.application import Sphinx

from doxtr_slice.exceptions import SliceExportError
from doxtr_slice.exporter import export_standalone_project
from doxtr_slice.models import (
    IncludeRule,
    LinkPolicyConfig,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
)


def test_export_rst_standalone_and_compile(kb_project: Path, tmp_path: Path) -> None:
    cfg = SliceConfig(
        slice=SliceMetadata(
            name="alex-export",
            title="Alex Standalone Guide",
            subtitle="Exported Edition",
            author="Jens Frey",
            structure=StructureMode.CUSTOM,
            include_intro=True,
            preface="Standalone preface.",
        ),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.PLAIN),
        includes=(
            IncludeRule(target="software-dev/intro-programming", include_children=False),
            IncludeRule(target="networking/routing/intro-mpls"),
            IncludeRule(target="networking/intro-networking", sections=("tcp", "udp")),
        ),
    )

    out_dir = tmp_path / "exported"
    res = export_standalone_project(
        cfg,
        kb_project,
        kb_project / "source",
        out_dir,
        use_sphinx_deps=True,
    )

    assert (out_dir / "source" / "conf.py").is_file()
    assert (out_dir / "source" / "index.rst").is_file()
    assert (out_dir / "doxtr.toml").is_file()
    assert res.report_path.is_file()

    # Preserved assets + dark companion + CSV + download + static + templates + xlink
    assert (out_dir / "source" / "software-dev" / "img" / "prog.png").is_file()
    assert (out_dir / "source" / "software-dev" / "img" / "prog_dark.png").is_file()
    assert (out_dir / "source" / "networking" / "img_tcp.png").is_file()
    assert (out_dir / "source" / "networking" / "data" / "ports.csv").is_file()
    assert (out_dir / "source" / "networking" / "data" / "sample.py").is_file()
    assert (out_dir / "source" / "_static" / "custom.css").is_file()
    assert (out_dir / "source" / "xlinks" / "links.xlink").is_file()
    # Excluded asset must NOT be copied!
    assert not (out_dir / "source" / "networking" / "img_osi_excluded.png").exists()
    # Excluded docs must NOT exist!
    assert not (out_dir / "source" / "networking" / "routing" / "bgp.rst").exists()

    # Sliced RST has rescued footnote [1] and pruned OSI Model
    net_rst = (out_dir / "source" / "networking" / "intro-networking.rst").read_text(
        encoding="utf-8"
    )
    assert "TCP" in net_rst
    assert "UDP" in net_rst
    assert ".. [1] RFC 793 defines TCP." in net_rst
    assert "The OSI model defines seven layers." not in net_rst
    assert "img_osi_excluded.png" not in net_rst

    # Compile the exported standalone project with Sphinx directly!
    built_html = out_dir / "build" / "html"
    app = Sphinx(
        srcdir=str(out_dir / "source"),
        confdir=str(out_dir / "source"),
        outdir=str(built_html),
        doctreedir=str(out_dir / "build" / "doctrees"),
        buildername="html",
    )
    app.build(force_all=True)

    rendered_net = (built_html / "networking" / "intro-networking.html").read_text(encoding="utf-8")
    assert "Common Ports" in rendered_net
    assert "RFC 793 defines TCP." in rendered_net
    rendered_mpls = (built_html / "networking" / "routing" / "intro-mpls.html").read_text(
        encoding="utf-8"
    )
    assert "|xlink-ref-" not in rendered_mpls


def test_export_myst_standalone_and_overwrite_guard(myst_project: Path, tmp_path: Path) -> None:
    cfg = SliceConfig(
        slice=SliceMetadata(name="myst-exp", title="MyST Export", structure=StructureMode.CUSTOM),
        includes=(IncludeRule(target="topic", sections=("kept-sec",)),),
    )
    out_dir = tmp_path / "myst_out"
    export_standalone_project(
        cfg, myst_project, myst_project / "source", out_dir, use_sphinx_deps=False
    )

    assert (out_dir / "source" / "img" / "arch.png").is_file()
    assert not (out_dir / "source" / "img" / "excluded.png").exists()
    topic_md = (out_dir / "source" / "topic.md").read_text(encoding="utf-8")
    assert "Kept Section" in topic_md
    assert "[^f1]: Rescued MyST footnote." in topic_md
    assert "Dropped Section" not in topic_md

    with pytest.raises(SliceExportError, match="not empty"):
        export_standalone_project(
            cfg, myst_project, myst_project / "source", out_dir, overwrite=False
        )

    # overwrite=True succeeds cleanly
    res2 = export_standalone_project(
        cfg, myst_project, myst_project / "source", out_dir, overwrite=True
    )
    assert res2.out_dir == out_dir.resolve()


def test_export_preserve_mode_and_groups(kb_project: Path, tmp_path: Path) -> None:
    from doxtr_slice.models import GroupSpec

    cfg = SliceConfig(
        slice=SliceMetadata(
            name="preserve-exp",
            title="Preserved Export",
            structure=StructureMode.PRESERVE,
            include_ancestor_body=False,
            replace_root_body=False,
        ),
        includes=(
            IncludeRule(
                target="networking/routing/intro-mpls",
                title="Custom MPLS Title",
            ),
        ),
    )
    out_pres = tmp_path / "out_pres"
    export_standalone_project(
        cfg, kb_project, kb_project / "source", out_pres, use_sphinx_deps=False
    )
    assert (out_pres / "source" / "networking" / "index.rst").is_file()
    assert (out_pres / "source" / "networking" / "routing" / "intro-mpls.rst").is_file()
    mpls_rst = (out_pres / "source" / "networking" / "routing" / "intro-mpls.rst").read_text(
        encoding="utf-8"
    )
    assert "Custom MPLS Title" in mpls_rst

    grp_cfg = SliceConfig(
        slice=SliceMetadata(
            name="grp-exp",
            title="Grouped Export",
            structure=StructureMode.CUSTOM,
            include_intro=False,
            preserve_section_nesting=False,
        ),
        groups=(
            GroupSpec(
                id="transport",
                title="Transport Group",
                preface="Transport protocols.",
                includes=(IncludeRule(target="networking/intro-networking", sections=("tcp",)),),
            ),
        ),
    )
    out_grp = tmp_path / "out_grp"
    export_standalone_project(
        grp_cfg, kb_project, kb_project / "source", out_grp, use_sphinx_deps=False
    )
    assert (out_grp / "source" / "_slice_groups" / "transport.rst").is_file()
    net_rst = (out_grp / "source" / "networking" / "intro-networking.rst").read_text(
        encoding="utf-8"
    )
    assert "TCP provides reliable ordered streams" in net_rst
    assert "Overview of transport protocols" not in net_rst
