"""Standalone editable Sphinx source project exporter (Mode 2)."""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import tomli_w

from doxtr_slice.config import save_slice_config
from doxtr_slice.exceptions import SliceExportError
from doxtr_slice.exporter.asset_collector import collect_export_assets
from doxtr_slice.exporter.source_slicer import slice_document_source
from doxtr_slice.models import SliceConfig, StructureMode
from doxtr_slice.resolver import audit_slice_plan, resolve_slice_plan
from doxtr_slice.scanner import scan_kb

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


@dataclass(frozen=True)
class ExportResult:
    """Summary of a standalone Sphinx source project export."""

    out_dir: Path
    source_dir: Path
    files_written: tuple[Path, ...]
    assets_copied: tuple[Path, ...]
    report_path: Path
    warnings: tuple[str, ...] = ()


def _render_root_index(
    config: SliceConfig,
    existing_title: str,
    blocks: tuple[tuple[str, tuple[str, ...]], ...],
    *,
    is_myst: bool = False,
) -> str:
    title = config.slice.title or existing_title or config.slice.name
    if is_myst:
        lines = [f"# {title}", ""]
        if config.slice.preface.strip():
            lines.extend([config.slice.preface.strip(), ""])
        for caption, entries in blocks:
            if not entries:
                continue
            lines.append("```{toctree}")
            lines.append(":maxdepth: 4")
            if caption:
                lines.append(f":caption: {caption}")
            lines.append("")
            for entry in entries:
                lines.append(f"/{entry}")
            lines.append("```")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    rule = "#" * max(len(title), 3)
    lines = [rule, title, rule, ""]
    if config.slice.preface.strip():
        lines.extend([config.slice.preface.strip(), ""])

    for caption, entries in blocks:
        if not entries:
            continue
        lines.append(".. toctree::")
        lines.append("   :maxdepth: 4")
        if caption:
            lines.append(f"   :caption: {caption}")
        lines.append("")
        for entry in entries:
            lines.append(f"   /{entry}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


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


def _render_conf_overrides(config: SliceConfig, fallback_rel: str) -> str:
    latex_name = config.output.latex_name or config.slice.name
    lines = [
        "",
        "# --- doxtr-slice overrides ---",
        "import importlib.util as _slice_importlib_util",
        "from pathlib import Path as _SlicePath",
        "",
    ]
    if config.slice.title:
        lines.append(f"project = {config.slice.title!r}")
        lines.append(f"html_title = {config.slice.title!r}")
        lines.append(f"epub_title = {config.slice.title!r}")
    if config.slice.author:
        lines.append(f"author = {config.slice.author!r}")
        lines.append(f"epub_author = {config.slice.author!r}")
    if config.slice.version:
        lines.append(f"version = {config.slice.version!r}")
        lines.append(f"release = {config.slice.version!r}")
    if config.slice.copyright:
        lines.append(f"copyright = {config.slice.copyright!r}")
    if config.output.html_theme:
        lines.append(f"html_theme = {config.output.html_theme!r}")
    if config.output.epub_theme:
        lines.append(f"epub_theme = {config.output.epub_theme!r}")

    lines.append(f"html_copy_source = {bool(config.slice.copy_source)!r}")
    lines.append(f"html_show_sourcelink = {bool(config.slice.copy_source)!r}")
    lines.append(
        "_slice_root = globals().get('root_doc') or globals().get('master_doc') or 'index'"
    )
    lines.append(
        "_slice_latex_escape = {'\\\\': r'\\textbackslash{}', '~': r'\\textasciitilde{}', '^': r'\\textasciicircum{}', '_': r'\\_', '%': r'\\%', '$': r'\\$', '#': r'\\#', '&': r'\\&', '{': r'\\{', '}': r'\\}'}"
    )
    lines.append(
        "_slice_esc = lambda s: ''.join(' ' if c == '\\n' else _slice_latex_escape.get(c, c) for c in str(s or '')).strip()"
    )
    lines.append(f"_slice_title = _slice_esc(globals().get('project', {config.slice.name!r}))")
    lines.append("_slice_author = _slice_esc(globals().get('author', ''))")
    lines.append(
        f"latex_documents = [(_slice_root, {f'{latex_name}.tex'!r}, _slice_title, _slice_author, 'manual')]"
    )

    if config.output.latex_toplevel_sectioning != "auto":
        lines.append(f"latex_toplevel_sectioning = {config.output.latex_toplevel_sectioning!r}")
    elif not config.groups and config.slice.structure == StructureMode.CUSTOM:
        lines.append("latex_toplevel_sectioning = 'chapter'")

    if config.slice.subtitle:
        lines.extend(
            [
                "if isinstance(globals().get('doxtr_title_page'), dict):",
                "    for _sc in ('light', 'dark'):",
                "        if isinstance(doxtr_title_page.get(_sc), dict):",
                f"            doxtr_title_page[_sc]['subtitle'] = {_esc_latex(config.slice.subtitle)!r}",
                "if isinstance(globals().get('doxtr_epub_cover_style'), dict):",
                f"    doxtr_epub_cover_style['subtitle'] = {config.slice.subtitle!r}",
            ]
        )

    lines.extend(
        [
            "if _slice_importlib_util.find_spec('doxtr_slice') is not None:",
            "    _slice_exts = globals().setdefault('extensions', [])",
            "    if isinstance(_slice_exts, list) and 'doxtr_slice' not in _slice_exts:",
            "        _slice_exts.append('doxtr_slice')",
            f"    slice_fallback_catalog = str((_SlicePath(__file__).resolve().parent / {fallback_rel!r}).resolve())",
            f"    slice_fallback_policy = {config.links.unresolved.value!r}",
            f"    slice_fallback_base_url = {config.links.base_url!r}",
            f"    slice_fallback_plain_suffix = {config.links.plain_suffix!r}",
            "",
        ]
    )
    return "\n".join(lines)


def _write_adapted_doxtr_toml(
    project_root: Path,
    out_dir: Path,
    config: SliceConfig,
) -> Path:
    src_toml = project_root / "doxtr.toml"
    data: dict[str, Any] = {}
    if src_toml.is_file():
        try:
            with src_toml.open("rb") as fh:
                parsed = tomllib.load(fh)
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            data = {}

    latex_name = config.output.latex_name or config.slice.name
    project_tbl = dict(data.get("project") or {})
    project_tbl["name"] = config.slice.name
    if config.slice.version:
        project_tbl["version"] = config.slice.version
    project_tbl["source_dir"] = "source"
    project_tbl["build_dir"] = "build"
    project_tbl["latex_name"] = latex_name
    data["project"] = project_tbl

    html_tbl = dict(data.get("html") or {})
    if config.output.html_theme:
        html_tbl["theme"] = config.output.html_theme
    if html_tbl:
        data["html"] = html_tbl

    pdf_tbl = dict(data.get("pdf") or {})
    pdf_tbl["light_filename"] = f"{latex_name}-light.pdf"
    pdf_tbl["dark_filename"] = f"{latex_name}-dark.pdf"
    data["pdf"] = pdf_tbl

    epub_tbl = dict(data.get("epub") or {})
    if config.output.epub_theme:
        epub_tbl["theme"] = config.output.epub_theme
    if epub_tbl:
        epub_tbl["filename"] = f"{latex_name}.epub"
        epub_tbl["light_filename"] = f"{latex_name}-light.epub"
        epub_tbl["dark_filename"] = f"{latex_name}-dark.epub"
        data["epub"] = epub_tbl

    verify_tbl = dict(data.get("verify") or {})
    verify_tbl["required_html_pages"] = ["index.html"]
    data["verify"] = verify_tbl

    out_toml = out_dir / "doxtr.toml"
    out_toml.write_text(str(tomli_w.dumps(data)), encoding="utf-8")
    return out_toml


def export_standalone_project(
    config: SliceConfig,
    project_root: Path,
    srcdir: Path,
    out_dir: Path,
    *,
    overwrite: bool = False,
    use_sphinx_deps: bool = True,
) -> ExportResult:
    """Export a curated slice into a standalone, editable Sphinx project in *out_dir*."""
    resolved_proj = project_root.resolve()
    resolved_src = srcdir.resolve()
    resolved_out = out_dir.resolve()

    if (
        resolved_out == resolved_proj
        or resolved_out == resolved_src
        or resolved_src.is_relative_to(resolved_out)
        or resolved_out.is_relative_to(resolved_src)
    ):
        raise SliceExportError(
            f"Refusing to export into unsafe destination '{resolved_out}' overlapping project/source."
        )

    if resolved_out.exists():
        if any(resolved_out.iterdir()):
            if not overwrite:
                raise SliceExportError(
                    f"Destination directory '{resolved_out}' is not empty. Pass --overwrite to replace it."
                )
            shutil.rmtree(resolved_out)

    out_source = resolved_out / "source"
    out_source.mkdir(parents=True, exist_ok=True)

    index = scan_kb(resolved_src)
    plan = resolve_slice_plan(config, index)
    audit = audit_slice_plan(plan, index)

    active_docnames = (
        {index.root_doc} | set(plan.kept_docs) | {vg.docname for vg in plan.virtual_groups}
    )

    files_written: list[Path] = []
    kept_sources: dict[str, tuple[Path, str]] = {}

    for docname in plan.kept_docs:
        doc = index.docs[docname]
        spec = plan.doc_specs[docname]
        raw_text = doc.source_path.read_text(encoding="utf-8-sig")
        sliced_text = slice_document_source(raw_text, doc, spec, active_docnames)
        rel = doc.source_path.resolve().relative_to(resolved_src)
        dest = out_source / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(sliced_text, encoding="utf-8")
        files_written.append(dest)
        kept_sources[docname] = (doc.source_path, sliced_text)

    # Write virtual group pages.
    for vg in plan.virtual_groups:
        vg_dest = out_source / f"{vg.docname}.rst"
        vg_dest.parent.mkdir(parents=True, exist_ok=True)
        underline = "#" * max(len(vg.title), 3)
        vg_lines = [underline, vg.title, underline, ""]
        if vg.preface.strip():
            vg_lines.extend([vg.preface.strip(), ""])
        vg_lines.extend([".. toctree::", "   :maxdepth: 4", ""])
        for child in vg.children_docnames:
            vg_lines.append(f"   /{child}")
        vg_lines.append("")
        vg_dest.write_text("\n".join(vg_lines), encoding="utf-8")
        files_written.append(vg_dest)

    # Write root index.rst (or root_doc).
    root_doc_node = index.docs.get(index.root_doc)
    root_rel = (
        root_doc_node.source_path.resolve().relative_to(resolved_src)
        if root_doc_node is not None
        else Path(f"{index.root_doc}.rst")
    )
    root_dest = out_source / root_rel
    root_dest.parent.mkdir(parents=True, exist_ok=True)
    rewrite_root = config.slice.structure == StructureMode.CUSTOM or (
        config.slice.replace_root_body and bool(config.slice.title or config.slice.preface)
    )
    if rewrite_root or root_doc_node is None:
        root_text = _render_root_index(
            config,
            root_doc_node.title if root_doc_node else "",
            plan.root_toctree_blocks,
            is_myst=(
                root_doc_node is not None and root_doc_node.suffix.lower() in {".md", ".markdown"}
            ),
        )
    else:
        raw_root = root_doc_node.source_path.read_text(encoding="utf-8-sig")
        from doxtr_slice.models import DocSliceSpec

        root_spec = DocSliceSpec(
            docname=index.root_doc,
            full_doc=True,
            title_override=config.slice.title,
        )
        root_text = slice_document_source(raw_root, root_doc_node, root_spec, active_docnames)
    root_dest.write_text(root_text, encoding="utf-8")
    files_written.append(root_dest)
    if root_doc_node is not None:
        kept_sources[index.root_doc] = (root_doc_node.source_path, root_text)

    # Persist slice profile and fallback catalog for excluded links.
    saved_profile = save_slice_config(config, resolved_out / "slices" / f"{config.slice.name}.toml")
    files_written.append(saved_profile)

    fallback_catalog_path = out_source / "_slice_fallback_catalog.json"
    catalog_payload = {
        "labels": index.label_map,
        "slugs": index.slug_map,
        "docs": {d: {"title": node.title} for d, node in index.docs.items()},
    }
    fallback_catalog_path.write_text(json.dumps(catalog_payload, indent=2) + "\n", encoding="utf-8")
    files_written.append(fallback_catalog_path)

    # Collect and copy required assets preserving relative layout.
    assets, collect_warnings = collect_export_assets(
        resolved_src,
        kept_sources,
        index,
        slice_config_path=saved_profile,
        use_sphinx_deps=use_sphinx_deps,
    )
    assets_copied: list[Path] = []
    for asset_src in sorted(assets):
        rel_asset = asset_src.resolve().relative_to(resolved_src)
        asset_dest = out_source / rel_asset
        asset_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(asset_src, asset_dest)
        assets_copied.append(asset_dest)

    # Copy docutils.conf if present and write adapted conf.py.
    docutils_src = resolved_src / "docutils.conf"
    if docutils_src.is_file():
        docutils_dest = out_source / "docutils.conf"
        shutil.copy2(docutils_src, docutils_dest)
        files_written.append(docutils_dest)

    conf_src = resolved_src / "conf.py"
    conf_base = conf_src.read_text(encoding="utf-8-sig") if conf_src.is_file() else ""
    conf_dest = out_source / "conf.py"
    conf_dest.write_text(
        conf_base.rstrip() + "\n" + _render_conf_overrides(config, fallback_catalog_path.name),
        encoding="utf-8",
    )
    files_written.append(conf_dest)

    doxtr_toml_path = _write_adapted_doxtr_toml(resolved_proj, resolved_out, config)
    files_written.append(doxtr_toml_path)

    report_path = resolved_out / "slice-report.json"
    report_payload = {
        "slice_name": config.slice.name,
        "structure": config.slice.structure.value,
        "kept_docs": list(audit.kept_docs),
        "partial_docs": list(audit.partial_docs),
        "auto_included_docs": list(audit.auto_included_docs),
        "assets_copied": [p.relative_to(out_source).as_posix() for p in assets_copied],
        "unresolved_refs_count": len(audit.unresolved_refs),
        "unresolved_refs": [asdict(r) for r in audit.unresolved_refs],
        "warnings": [*audit.warnings, *collect_warnings],
    }
    report_path.write_text(json.dumps(report_payload, indent=2) + "\n", encoding="utf-8")
    files_written.append(report_path)

    return ExportResult(
        out_dir=resolved_out,
        source_dir=out_source,
        files_written=tuple(files_written),
        assets_copied=tuple(assets_copied),
        report_path=report_path,
        warnings=(*audit.warnings, *collect_warnings),
    )
