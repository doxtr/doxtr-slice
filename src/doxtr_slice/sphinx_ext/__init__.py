"""Sphinx extension entry point and lifecycle hooks for ``doxtr-slice``."""

from __future__ import annotations

import copy
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sphinx.project import Project
from sphinx.util import logging

try:
    from sphinx.util._pathlib import _StrPath as _SphinxPath
except ImportError:  # Sphinx < 8.1
    _SphinxPath = Path  # type: ignore[assignment,misc]

from doxtr_slice import __version__
from doxtr_slice.config import discover_slice_config, load_slice_config
from doxtr_slice.exceptions import SliceConfigError, SliceLinkError
from doxtr_slice.exporter.source_slicer import _filter_myst_toctrees, _filter_rst_toctrees
from doxtr_slice.models import (
    DocNode,
    KBIndex,
    LinkPolicyConfig,
    ResolvedPlan,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
)
from doxtr_slice.resolver import resolve_slice_plan
from doxtr_slice.scanner import scan_kb
from doxtr_slice.sphinx_ext.links import handle_missing_reference
from doxtr_slice.sphinx_ext.pruner import SlicePruneTransform
from doxtr_slice.sphinx_ext.state import SliceBuildState

if TYPE_CHECKING:
    from sphinx.application import Sphinx
    from sphinx.config import Config
    from sphinx.environment import BuildEnvironment

logger = logging.getLogger(__name__)


class _SliceProject(Project):
    """Picklable :class:`sphinx.project.Project` subclass supporting virtual group docs."""

    _slice_virtual_paths: dict[str, Path]

    def doc2path(self, docname: str, absolute: bool) -> Any:
        vpaths: dict[str, Path] = getattr(self, "_slice_virtual_paths", {})
        vpath = vpaths.get(docname)
        if vpath is not None:
            if absolute:
                return _SphinxPath(vpath)
            return _SphinxPath(f"{docname}.rst")
        return super().doc2path(docname, absolute)


def _resolve_active_slice_config_path(app: Sphinx, raw_value: str) -> Path:
    project_root = Path(app.srcdir).resolve().parent
    candidate = Path(raw_value)
    if candidate.is_absolute() and candidate.is_file():
        return candidate
    for base in (Path.cwd(), project_root, Path(app.srcdir).resolve()):
        p = (base / candidate).resolve()
        if p.is_file():
            return p
    return discover_slice_config(raw_value, project_root)


_LATEX_ESCAPE_MAP = {
    "\\": r"\textbackslash{}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "_": r"\_",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "&": r"\&",
    "{": r"\{",
    "}": r"\}",
}


def _esc_latex(text: str) -> str:
    return "".join(" " if ch == "\n" else _LATEX_ESCAPE_MAP.get(ch, ch) for ch in text).strip()


def _apply_config_overrides(config: Config, state: SliceBuildState) -> None:
    slice_cfg = state.config.slice
    out_cfg = state.config.output
    plan = state.plan

    if slice_cfg.title:
        config.project = slice_cfg.title
        config.html_title = slice_cfg.title
        config.epub_title = slice_cfg.title
    if slice_cfg.author:
        config.author = slice_cfg.author
        config.epub_author = slice_cfg.author
    if slice_cfg.version:
        config.version = slice_cfg.version
        config.release = slice_cfg.version
    if slice_cfg.copyright:
        config.copyright = slice_cfg.copyright

    if out_cfg.html_theme:
        config.html_theme = out_cfg.html_theme
    if out_cfg.epub_theme:
        config.epub_theme = out_cfg.epub_theme

    # Prevent raw unsliced source leak via _sources/ unless explicitly enabled.
    config.html_copy_source = bool(slice_cfg.copy_source)
    config.html_show_sourcelink = bool(slice_cfg.copy_source)

    latex_name = out_cfg.latex_name or slice_cfg.name
    existing_docs = list(getattr(config, "latex_documents", []) or [])
    if existing_docs:
        first = existing_docs[0]
        startdoc = first[0] if len(first) > 0 else config.root_doc
        raw_title = slice_cfg.title or (first[2] if len(first) > 2 else config.project)
        raw_author = slice_cfg.author or (first[3] if len(first) > 3 else config.author)
        docclass = first[4] if len(first) > 4 else "manual"
        config.latex_documents = [
            (startdoc, f"{latex_name}.tex", _esc_latex(raw_title), _esc_latex(raw_author), docclass)
        ]
    else:
        config.latex_documents = [
            (
                config.root_doc,
                f"{latex_name}.tex",
                _esc_latex(config.project),
                _esc_latex(config.author),
                "manual",
            )
        ]

    if slice_cfg.subtitle:
        tp = getattr(config, "doxtr_title_page", None)
        if isinstance(tp, dict):
            tp_copy = copy.deepcopy(tp)
            escaped_sub = _esc_latex(slice_cfg.subtitle)
            for scheme in ("light", "dark"):
                if isinstance(tp_copy.get(scheme), dict):
                    tp_copy[scheme]["subtitle"] = escaped_sub
            if "light" not in tp_copy and "dark" not in tp_copy:
                tp_copy["subtitle"] = escaped_sub
            config.doxtr_title_page = tp_copy

        epub_cover = getattr(config, "doxtr_epub_cover_style", None)
        if isinstance(epub_cover, dict):
            cover_copy = copy.deepcopy(epub_cover)
            cover_copy["subtitle"] = slice_cfg.subtitle
            config.doxtr_epub_cover_style = cover_copy

    sec_mode = out_cfg.latex_toplevel_sectioning
    if sec_mode == "auto":
        if plan.virtual_groups or (
            slice_cfg.structure == StructureMode.PRESERVE
            and getattr(config, "latex_toplevel_sectioning", "") == "part"
            and bool(plan.ancestor_docs)
        ):
            config.latex_toplevel_sectioning = "part"
        else:
            config.latex_toplevel_sectioning = "chapter"
    else:
        config.latex_toplevel_sectioning = sec_mode


def _materialize_virtual_groups(app: Sphinx, state: SliceBuildState) -> None:
    if not state.plan.virtual_groups:
        return
    vg_dir = Path(app.doctreedir) / "_slice_groups"
    vg_dir.mkdir(parents=True, exist_ok=True)
    for vg in state.plan.virtual_groups:
        target = vg_dir / f"{vg.group_id}.rst"
        underline = "#" * max(len(vg.title), 3)
        parts = [underline, vg.title, underline, ""]
        if vg.preface.strip():
            parts.extend([vg.preface.strip(), ""])
        parts.extend([".. toctree::", "   :maxdepth: 4", ""])
        for child in vg.children_docnames:
            parts.append(f"   /{child}")
        parts.append("")
        content = "\n".join(parts)
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
            target.write_text(content, encoding="utf-8")
        state.virtual_group_paths[vg.docname] = target
        state.virtual_groups_by_doc[vg.docname] = vg


def _init_fallback_catalog_state(app: Sphinx, config: Config, catalog_raw: str) -> None:
    cat_path = Path(catalog_raw)
    if not cat_path.is_absolute():
        cat_path = (Path(app.srcdir) / cat_path).resolve()
    if not cat_path.is_file():
        app._doxtr_slice_state = None  # type: ignore[attr-defined]
        return

    raw = json.loads(cat_path.read_text(encoding="utf-8"))
    policy_str = str(getattr(config, "slice_fallback_policy", "plain") or "plain").lower()
    try:
        policy = UnresolvedLinkPolicy(policy_str)
    except ValueError:
        policy = UnresolvedLinkPolicy.PLAIN

    base_url = str(getattr(config, "slice_fallback_base_url", "") or "")
    plain_suffix = str(getattr(config, "slice_fallback_plain_suffix", "") or "")

    labels_raw = raw.get("labels", {})
    label_map: dict[str, tuple[str, str, str]] = {
        str(k): (str(v[0]), str(v[1]), str(v[2]))
        for k, v in labels_raw.items()
        if isinstance(v, (list, tuple)) and len(v) >= 3
    }
    slugs_raw = raw.get("slugs", {})
    slug_map: dict[str, list[tuple[str, str, str]]] = {
        str(k): [
            (str(e[0]), str(e[1]), str(e[2]))
            for e in entries
            if isinstance(e, (list, tuple)) and len(e) >= 3
        ]
        for k, entries in slugs_raw.items()
        if isinstance(entries, list)
    }
    docs_raw = raw.get("docs", {})
    docs: dict[str, DocNode] = {
        str(d): DocNode(
            docname=str(d),
            source_path=Path(app.srcdir) / f"{d}.rst",
            title=str(meta.get("title", d) if isinstance(meta, dict) else d),
            suffix=".rst",
        )
        for d, meta in docs_raw.items()
    }

    dummy_cfg = SliceConfig(
        slice=SliceMetadata(name="exported-slice"),
        links=LinkPolicyConfig(
            unresolved=policy,
            base_url=base_url,
            plain_suffix=plain_suffix,
            report=False,
        ),
    )
    dummy_index = KBIndex(
        srcdir=Path(app.srcdir).resolve(),
        root_doc=str(getattr(config, "root_doc", "index") or "index"),
        source_suffixes=(".rst",),
        exclude_patterns=(),
        docs=docs,
        label_map=label_map,
        slug_map=slug_map,
        toctree_parents={},
        root_order=(),
    )
    dummy_plan = ResolvedPlan(
        config=dummy_cfg,
        kept_docs=(),
        doc_specs={},
        ancestor_docs=frozenset(),
        virtual_groups=(),
        root_toctree_blocks=(),
        auto_included=frozenset(),
    )
    app._doxtr_slice_state = SliceBuildState(  # type: ignore[attr-defined]
        config=dummy_cfg,
        kb_index=dummy_index,
        plan=dummy_plan,
        fallback_only=True,
    )


def _on_config_inited(app: Sphinx, config: Config) -> None:
    raw_cfg = str(getattr(config, "slice_config", "") or "").strip()
    if not raw_cfg:
        raw_cfg = os.environ.get("DOXTR_SLICE_CONFIG", "").strip()
    if not raw_cfg:
        fallback_raw = str(getattr(config, "slice_fallback_catalog", "") or "").strip()
        if fallback_raw:
            _init_fallback_catalog_state(app, config, fallback_raw)
        else:
            app._doxtr_slice_state = None  # type: ignore[attr-defined]
        return

    cfg_path = _resolve_active_slice_config_path(app, raw_cfg)
    if not cfg_path.is_file():
        raise SliceConfigError(f"Slice config file not found: {cfg_path}")

    slice_cfg = load_slice_config(cfg_path)
    srcdir = Path(app.srcdir).resolve()
    kb_index = scan_kb(srcdir, root_doc_override=str(getattr(config, "root_doc", "") or "") or None)
    plan = resolve_slice_plan(slice_cfg, kb_index)

    active_docs = (
        {kb_index.root_doc} | set(plan.kept_docs) | {vg.docname for vg in plan.virtual_groups}
    )

    state = SliceBuildState(
        config=slice_cfg,
        kb_index=kb_index,
        plan=plan,
        active_docnames=active_docs,
    )
    app._doxtr_slice_state = state  # type: ignore[attr-defined]

    _apply_config_overrides(config, state)
    _materialize_virtual_groups(app, state)

    # Exclude all unselected KB docs before Sphinx discovers/parses files.
    existing_excludes = list(getattr(config, "exclude_patterns", []) or [])
    for docname, doc in kb_index.docs.items():
        if docname not in active_docs:
            rel_posix = doc.source_path.resolve().relative_to(srcdir).as_posix()
            if rel_posix not in existing_excludes:
                existing_excludes.append(rel_posix)
    config.exclude_patterns = existing_excludes


def _register_virtual_groups_on_env(env: BuildEnvironment, state: SliceBuildState) -> None:
    if not state.virtual_group_paths:
        return
    env.project.__class__ = _SliceProject
    env.project._slice_virtual_paths = dict(state.virtual_group_paths)  # type: ignore[attr-defined]
    for vdoc_name in state.virtual_group_paths:
        env.project.docnames.add(vdoc_name)
        rel_path = Path(f"{vdoc_name}.rst")
        env.project._docname_to_path[vdoc_name] = rel_path
        env.project._path_to_docname[rel_path] = vdoc_name


def _on_builder_inited(app: Sphinx) -> None:
    state: SliceBuildState | None = getattr(app, "_doxtr_slice_state", None)
    if state is None or state.fallback_only:
        return
    if not state.config.slice.copy_source and hasattr(app.builder, "copysource"):
        app.builder.copysource = False


def _on_source_read(app: Sphinx, docname: str, source: list[str]) -> None:
    state: SliceBuildState | None = getattr(app, "_doxtr_slice_state", None)
    if state is None or state.fallback_only or not source:
        return
    if docname in state.virtual_groups_by_doc:
        return
    doc_node = state.kb_index.docs.get(docname)
    is_myst = doc_node is not None and doc_node.suffix.lower() in {".md", ".markdown"}
    lines = source[0].splitlines()
    filtered = (
        _filter_myst_toctrees(lines, docname, state.active_docnames)
        if is_myst
        else _filter_rst_toctrees(lines, docname, state.active_docnames)
    )
    source[0] = "\n".join(filtered) + ("\n" if source[0].endswith("\n") else "")


def _on_env_get_outdated(
    app: Sphinx,
    env: BuildEnvironment,
    added: set[str],
    changed: set[str],
    removed: set[str],
) -> list[str]:
    state: SliceBuildState | None = getattr(app, "_doxtr_slice_state", None)
    if state is None or state.fallback_only:
        return []
    env._doxtr_slice_state = state  # type: ignore[attr-defined]
    _register_virtual_groups_on_env(env, state)
    env.found_docs.intersection_update(state.active_docnames)
    added.intersection_update(state.active_docnames)
    changed.intersection_update(state.active_docnames)

    must_read = [state.kb_index.root_doc, *state.virtual_group_paths.keys()]
    return [d for d in must_read if d in env.found_docs]


def _on_env_before_read_docs(
    app: Sphinx,
    env: BuildEnvironment,
    docnames: list[str],
) -> None:
    state: SliceBuildState | None = getattr(app, "_doxtr_slice_state", None)
    if state is None or state.fallback_only:
        return
    env._doxtr_slice_state = state  # type: ignore[attr-defined]
    _register_virtual_groups_on_env(env, state)
    env.found_docs.intersection_update(state.active_docnames)

    filtered = [d for d in docnames if d in state.active_docnames]
    for must_doc in (state.kb_index.root_doc, *state.virtual_group_paths.keys()):
        if must_doc in env.found_docs and must_doc not in filtered:
            filtered.append(must_doc)
    docnames[:] = filtered


def _on_build_finished(app: Sphinx, exception: Exception | None) -> None:
    state: SliceBuildState | None = getattr(app, "_doxtr_slice_state", None)
    if exception is not None or state is None:
        return

    if state.config.links.report:
        custom_report = str(getattr(app.config, "slice_report_path", "") or "").strip()
        report_path = (
            Path(custom_report) if custom_report else (Path(app.outdir) / "slice-report.json")
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "slice_name": state.config.slice.name,
            "structure": state.config.slice.structure.value,
            "kept_docs": list(state.plan.kept_docs),
            "partial_docs": [
                d for d in state.plan.kept_docs if not state.plan.doc_specs[d].full_doc
            ],
            "auto_included_docs": sorted(state.plan.auto_included),
            "pruned_docs_count": state.pruned_docs_count,
            "pruned_sections_count": state.pruned_sections_count,
            "unresolved_refs_count": len(state.unresolved_refs),
            "unresolved_refs": [asdict(r) for r in state.unresolved_refs],
            "warnings": list(state.plan.warnings),
        }
        report_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    logger.info(
        "[doxtr-slice] Built '%s': %d document(s), %d pruned section(s), %d unresolved ref(s) handled (%s).",
        state.config.slice.name,
        len(state.plan.kept_docs),
        state.pruned_sections_count,
        len(state.unresolved_refs),
        state.config.links.unresolved.value,
    )

    if state.config.links.unresolved == UnresolvedLinkPolicy.ERROR and state.unresolved_refs:
        details = "; ".join(
            f"{r.source_doc}:{r.source_line or '?'} -> {r.reftype}:{r.reftarget}"
            for r in state.unresolved_refs[:10]
        )
        extra = (
            f" (+{len(state.unresolved_refs) - 10} more)" if len(state.unresolved_refs) > 10 else ""
        )
        raise SliceLinkError(
            f"[doxtr-slice] {len(state.unresolved_refs)} unresolved cross-reference(s) "
            f"under policy 'error': {details}{extra}"
        )


def setup(app: Sphinx) -> dict[str, Any]:
    """Set up the ``doxtr-slice`` Sphinx extension."""
    app.add_config_value("slice_config", "", "env")
    app.add_config_value("slice_report_path", "", "env")
    app.add_config_value("slice_fallback_catalog", "", "env")
    app.add_config_value("slice_fallback_policy", "plain", "env")
    app.add_config_value("slice_fallback_base_url", "", "env")
    app.add_config_value("slice_fallback_plain_suffix", "", "env")

    app.connect("config-inited", _on_config_inited, priority=400)
    app.connect("builder-inited", _on_builder_inited, priority=500)
    app.connect("source-read", _on_source_read, priority=100)
    app.connect("env-get-outdated", _on_env_get_outdated, priority=100)
    app.connect("env-before-read-docs", _on_env_before_read_docs, priority=100)
    app.add_transform(SlicePruneTransform)
    app.connect("missing-reference", handle_missing_reference, priority=900)
    app.connect("build-finished", _on_build_finished, priority=900)

    return {
        "version": __version__,
        "parallel_read_safe": False,
        "parallel_write_safe": True,
    }
