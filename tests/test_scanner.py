"""Tests for RST and MyST Markdown KB structural scanning."""

from __future__ import annotations

from pathlib import Path

from doxtr_slice.scanner import parse_conf_py_metadata, scan_kb, slugify


def test_slugify_normalization() -> None:
    assert slugify("Introduction to MPLS!") == "introduction-to-mpls"
    assert slugify("Über TCP/UDP") == "uber-tcp-udp"


def test_scan_rst_kb_ignores_code_blocks_and_parses_sections(kb_project: Path) -> None:
    index = scan_kb(kb_project / "source")

    assert index.root_doc == "index"
    assert "networking/intro-networking" in index.docs
    assert "software-dev/intro-programming" in index.docs

    net_doc = index.docs["networking/intro-networking"]
    # Fake Heading Inside Code must NOT appear as a section!
    all_titles = []

    def _collect(secs):
        for s in secs:
            all_titles.append(s.title)
            _collect(s.children)

    _collect(net_doc.sections)
    assert "Fake Heading Inside Code" not in all_titles
    assert "OSI Model" in all_titles
    assert "Transport Layer" in all_titles
    assert "TCP" in all_titles
    assert "UDP" in all_titles

    # Labels & assets
    assert "intro-net" in index.label_map
    assert "tcp-sec" in index.label_map
    assert "bgp-guide" in index.label_map
    assert any(a.raw_path == "data/ports.csv" for a in net_doc.assets)
    assert any(a.raw_path == "./img_tcp.png" for a in net_doc.assets)
    assert any(a.raw_path == "data/sample.py" for a in net_doc.assets)
    assert any(
        r.reftype == "doc" and r.reftarget == "software-dev/advanced-compilers"
        for r in net_doc.outgoing_refs
    )


def test_scan_glob_toctree_and_conf_ast(tmp_path: Path) -> None:
    src = tmp_path / "source"
    (src / "guides").mkdir(parents=True)
    (src / "conf.py").write_text(
        """
master_doc = "home"
extensions = ["myst_parser"]
extensions.append("doxtr_slice")
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (src / "home.rst").write_text(
        """
Home
====

.. toctree::
   :glob:

   guides/*
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (src / "guides" / "one.rst").write_text("One\n===\n", encoding="utf-8")
    (src / "guides" / "two.md").write_text("# Two\n", encoding="utf-8")

    meta = parse_conf_py_metadata(src / "conf.py")
    assert meta["root_doc"] == "home"
    assert meta["has_doxtr_slice"] is True
    assert ".md" in meta["source_suffix"]

    idx = scan_kb(src)
    assert idx.root_doc == "home"
    assert idx.docs["home"].toctree_entries == ("guides/one", "guides/two")


def test_scan_myst_kb(myst_project: Path) -> None:
    idx = scan_kb(myst_project / "source")
    assert idx.root_doc == "index"
    assert ".md" in idx.source_suffixes
    assert idx.docs["index"].toctree_entries == ("topic", "excluded")

    topic = idx.docs["topic"]
    titles = [s.title for s in topic.sections] + [
        c.title for s in topic.sections for c in s.children
    ]
    assert "Not a real heading" not in titles
    assert "Kept Section" in titles
    assert "Dropped Section" in titles
    assert "kept-sec" in idx.label_map
    assert any(a.raw_path == "img/arch.png" for a in topic.assets)
