"""End-to-end Sphinx build tests for doctree pruning, assets, link policies, builders, and shims."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from sphinx.application import Sphinx

from doxtr_slice.config import save_slice_config
from doxtr_slice.exceptions import SliceLinkError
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
from doxtr_slice.sphinx_ext.shim import create_conf_shim


def _run_sphinx(
    srcdir: Path,
    outdir: Path,
    doctreedir: Path,
    *,
    builder: str = "html",
    slice_cfg_path: Path | None = None,
    confdir: Path | None = None,
) -> Sphinx:
    overrides: dict[str, object] = {}
    if slice_cfg_path is not None:
        overrides["slice_config"] = str(slice_cfg_path.resolve())
    app = Sphinx(
        srcdir=str(srcdir),
        confdir=str(confdir or srcdir),
        outdir=str(outdir),
        doctreedir=str(doctreedir),
        buildername=builder,
        confoverrides=overrides,
        warningiserror=False,
    )
    app.build(force_all=True)
    return app


def test_sphinx_custom_slice_html_assets_footnotes_and_xlinks(
    kb_project: Path, tmp_path: Path
) -> None:
    cfg = SliceConfig(
        slice=SliceMetadata(
            name="alex-mpls",
            title="Programming & MPLS for Alex",
            author="Jens Frey",
            version="1.0",
            structure=StructureMode.CUSTOM,
            include_intro=True,
            preface="Welcome **Alex**!",
        ),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.PLAIN, report=True),
        includes=(
            IncludeRule(target="software-dev/intro-programming", include_children=False),
            IncludeRule(target="networking/routing/intro-mpls"),
            IncludeRule(target="networking/intro-networking", sections=("tcp", "udp")),
        ),
        excludes=(
            ExcludeRule(target="software-dev/intro-programming", sections=("internal-notes",)),
        ),
    )
    cfg_path = save_slice_config(cfg, kb_project / "slices" / "alex.toml")

    out_html = tmp_path / "build" / "html"
    _run_sphinx(kb_project / "source", out_html, tmp_path / "doctrees", slice_cfg_path=cfg_path)

    # Privacy: raw unsliced _sources must NOT exist when copy_source = False.
    assert not (out_html / "_sources").exists()

    index_html = (out_html / "index.html").read_text(encoding="utf-8")
    assert "Programming &amp; MPLS for Alex" in index_html
    assert "Welcome" in index_html and "<strong>Alex</strong>" in index_html
    assert "Advanced Compilers" not in index_html
    assert "BGP" not in index_html

    # Excluded HTML documents must not be generated.
    assert not (out_html / "software-dev" / "advanced-compilers.html").exists()
    assert not (out_html / "networking" / "routing" / "bgp.html").exists()

    # Partial networking doc keeps TCP, UDP, CSV table, substitution, rescued footnote [1],
    # and excludes OSI Model + img_osi_excluded.png!
    net_html = (out_html / "networking" / "intro-networking.html").read_text(encoding="utf-8")
    assert "TCP" in net_html
    assert "UDP" in net_html
    assert "Common Ports" in net_html
    assert "RFC 793 defines TCP." in net_html
    assert "IPv4" in net_html
    assert "img_tcp.png" in net_html
    assert "img_osi_excluded.png" not in net_html
    assert "Seven layers" not in net_html

    # Image asset filtering: excluded image must NOT be copied to _images/!
    copied_imgs = (
        {p.name for p in (out_html / "_images").glob("*")}
        if (out_html / "_images").is_dir()
        else set()
    )
    assert "img_tcp.png" in copied_imgs
    assert "mpls.png" in copied_imgs
    assert "prog.png" in copied_imgs
    assert "img_osi_excluded.png" not in copied_imgs

    # doxtr-xlink placeholder must NEVER appear raw in MPLS HTML!
    mpls_html = (out_html / "networking" / "routing" / "intro-mpls.html").read_text(
        encoding="utf-8"
    )
    assert "|xlink-ref-" not in mpls_html
    assert "BGP Deep Dive" in mpls_html

    # Internal Notes excluded from intro-programming
    prog_html = (out_html / "software-dev" / "intro-programming.html").read_text(encoding="utf-8")
    assert "Variables and Types" in prog_html
    assert "Secret draft notes" not in prog_html
    assert "Python" in prog_html

    # Search index excludes pruned docs
    search_js = (out_html / "searchindex.js").read_text(encoding="utf-8")
    assert "advanced-compilers" not in search_js

    # slice-report.json exists and records unresolved refs
    report = json.loads((out_html / "slice-report.json").read_text(encoding="utf-8"))
    assert report["slice_name"] == "alex-mpls"
    assert report["unresolved_refs_count"] >= 2


def test_sphinx_include_intro_false_and_flatten_nesting(kb_project: Path, tmp_path: Path) -> None:
    cfg = SliceConfig(
        slice=SliceMetadata(
            name="flat-no-intro",
            structure=StructureMode.CUSTOM,
            include_intro=False,
            preserve_section_nesting=False,
        ),
        includes=(IncludeRule(target="networking/intro-networking", sections=("tcp",)),),
    )
    cfg_path = save_slice_config(cfg, tmp_path / "flat.toml")
    out_html = tmp_path / "html"
    _run_sphinx(kb_project / "source", out_html, tmp_path / "doctrees", slice_cfg_path=cfg_path)

    net_html = (out_html / "networking" / "intro-networking.html").read_text(encoding="utf-8")
    assert "TCP provides reliable ordered streams" in net_html
    assert "computer networks running" not in net_html
    assert "Overview of transport protocols" not in net_html
    assert "UDP provides datagrams" not in net_html


def test_sphinx_external_and_error_link_policies(kb_project: Path, tmp_path: Path) -> None:
    ext_cfg = SliceConfig(
        slice=SliceMetadata(name="ext-links", structure=StructureMode.CUSTOM),
        links=LinkPolicyConfig(
            unresolved=UnresolvedLinkPolicy.EXTERNAL,
            base_url="https://docs.example.org/kb/",
        ),
        includes=(IncludeRule(target="networking/routing/intro-mpls"),),
    )
    ext_path = save_slice_config(ext_cfg, tmp_path / "ext.toml")
    ext_out = tmp_path / "ext_html"
    _run_sphinx(kb_project / "source", ext_out, tmp_path / "dt1", slice_cfg_path=ext_path)

    mpls_html = (ext_out / "networking" / "routing" / "intro-mpls.html").read_text(encoding="utf-8")
    assert "https://docs.example.org/kb/networking/routing/bgp.html" in mpls_html

    err_cfg = SliceConfig(
        slice=SliceMetadata(name="err-links", structure=StructureMode.CUSTOM),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.ERROR),
        includes=(IncludeRule(target="networking/routing/intro-mpls"),),
    )
    err_path = save_slice_config(err_cfg, tmp_path / "err.toml")
    with pytest.raises(SliceLinkError, match="unresolved cross-reference"):
        _run_sphinx(
            kb_project / "source", tmp_path / "err_html", tmp_path / "dt2", slice_cfg_path=err_path
        )

    warn_cfg = SliceConfig(
        slice=SliceMetadata(name="warn-links", structure=StructureMode.CUSTOM),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.WARN, plain_suffix=" [missing]"),
        includes=(IncludeRule(target="networking/routing/intro-mpls"),),
    )
    warn_path = save_slice_config(warn_cfg, tmp_path / "warn.toml")
    warn_out = tmp_path / "warn_html"
    _run_sphinx(kb_project / "source", warn_out, tmp_path / "dt3", slice_cfg_path=warn_path)
    assert "[missing]" in (warn_out / "networking" / "routing" / "intro-mpls.html").read_text(
        encoding="utf-8"
    )

    # Preserve mode with ancestor body stripped + auto_include end-to-end
    pres_cfg = SliceConfig(
        slice=SliceMetadata(
            name="pres-auto",
            structure=StructureMode.PRESERVE,
            include_ancestor_body=False,
            replace_root_body=False,
        ),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.AUTO_INCLUDE, auto_include_depth=1),
        includes=(IncludeRule(target="networking/routing/intro-mpls"),),
    )
    pres_path = save_slice_config(pres_cfg, tmp_path / "pres.toml")
    pres_out = tmp_path / "pres_html"
    _run_sphinx(kb_project / "source", pres_out, tmp_path / "dt4", slice_cfg_path=pres_path)
    assert (pres_out / "networking" / "routing" / "bgp.html").is_file()
    net_idx = (pres_out / "networking" / "index.html").read_text(encoding="utf-8")
    assert "Comprehensive networking handbook." not in net_idx


def test_sphinx_virtual_groups_singlehtml_latex_epub(kb_project: Path, tmp_path: Path) -> None:
    cfg = SliceConfig(
        slice=SliceMetadata(
            name="grouped-out",
            title="Grouped Primer",
            structure=StructureMode.CUSTOM,
        ),
        groups=(
            GroupSpec(
                id="foundations",
                title="Foundations",
                preface="Part I covers programming.",
                includes=(IncludeRule(target="software-dev/intro-programming"),),
            ),
            GroupSpec(
                id="mpls-part",
                title="MPLS Routing",
                includes=(IncludeRule(target="networking/routing/intro-mpls"),),
            ),
        ),
    )
    cfg_path = save_slice_config(cfg, tmp_path / "grp.toml")

    # HTML with virtual group doc stored in doctreedir
    html_out = tmp_path / "html"
    _run_sphinx(kb_project / "source", html_out, tmp_path / "dt_html", slice_cfg_path=cfg_path)
    assert (html_out / "_slice_groups" / "foundations.html").is_file()
    grp_html = (html_out / "_slice_groups" / "foundations.html").read_text(encoding="utf-8")
    assert "Part I covers programming." in grp_html

    # SingleHTML
    single_out = tmp_path / "single"
    _run_sphinx(
        kb_project / "source",
        single_out,
        tmp_path / "dt_single",
        builder="singlehtml",
        slice_cfg_path=cfg_path,
    )
    single_html = (single_out / "index.html").read_text(encoding="utf-8")
    assert "Programming flow diagram" in single_html
    assert "MPLS forwards packets" in single_html

    # LaTeX (checks .tex generation with part/chapter sectioning & virtual groups)
    latex_out = tmp_path / "latex"
    _run_sphinx(
        kb_project / "source",
        latex_out,
        tmp_path / "dt_latex",
        builder="latex",
        slice_cfg_path=cfg_path,
    )
    tex_file = latex_out / "grouped-out.tex"
    assert tex_file.is_file()
    tex_text = tex_file.read_text(encoding="utf-8")
    assert "Grouped Primer" in tex_text
    assert "Part I covers programming." in tex_text

    # EPUB3
    epub_out = tmp_path / "epub"
    _run_sphinx(
        kb_project / "source",
        epub_out,
        tmp_path / "dt_epub",
        builder="epub",
        slice_cfg_path=cfg_path,
    )
    epubs = list(epub_out.glob("*.epub"))
    assert len(epubs) == 1
    with zipfile.ZipFile(epubs[0]) as zf:
        names = set(zf.namelist())
        assert any("foundations.xhtml" in n for n in names)


def test_sphinx_myst_and_zero_touch_conf_shim(myst_project: Path, tmp_path: Path) -> None:
    # Note: myst_project/source/conf.py does NOT include doxtr_slice!
    cfg = SliceConfig(
        slice=SliceMetadata(
            name="myst-slice",
            title="MyST Curated Slice",
            structure=StructureMode.CUSTOM,
            include_intro=False,
        ),
        includes=(IncludeRule(target="topic", sections=("kept-sec",)),),
    )
    cfg_path = save_slice_config(cfg, tmp_path / "myst.toml")
    conf_shim = create_conf_shim(myst_project / "source", tmp_path / "shim")
    assert conf_shim != (myst_project / "source").resolve()

    out_html = tmp_path / "myst_html"
    _run_sphinx(
        myst_project / "source",
        out_html,
        tmp_path / "dt_myst",
        slice_cfg_path=cfg_path,
        confdir=conf_shim,
    )
    topic_html = (out_html / "topic.html").read_text(encoding="utf-8")
    assert "Kept Section" in topic_html
    assert "Rescued MyST footnote." in topic_html
    assert "Dropped Section" not in topic_html
    assert "Intro paragraph in MyST" not in topic_html
    copied_imgs = {p.name for p in (out_html / "_images").glob("*")}
    assert "arch.png" in copied_imgs
    assert "excluded.png" not in copied_imgs
