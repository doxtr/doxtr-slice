"""Multi-layer asset & dependency collector for Mode 2 standalone project export."""

from __future__ import annotations

import fnmatch
import io
import os
import posixpath
import re
import tempfile
from pathlib import Path
from typing import Any

from sphinx.application import Sphinx

from doxtr_slice.models import KBIndex
from doxtr_slice.scanner import _extract_inline_downloads
from doxtr_slice.sphinx_ext.shim import create_conf_shim

_DIRECTIVE_RE = re.compile(
    r"^(\s*(?:(?:[*+-]|\d+\.)\s+(?:-\s+)?)?)\.\.\s+([A-Za-z0-9_.:-]+)::\s*(.*)$"
)
_OPTION_RE = re.compile(r"^\s+:([A-Za-z0-9_.-]+):\s*(.*)$")
_MYST_FENCE_RE = re.compile(r"^(\s*)(`{3,}|:{3,})\{([A-Za-z0-9_.:-]+)\}\s*(.*)$")

_POSITIONAL_ASSET_DIRECTIVES = frozenset(
    {
        "image",
        "figure",
        "include",
        "literalinclude",
        "d2",
        "drawio-image",
        "drawio-figure",
        "uml",
        "plantuml",
        "diagrams",
        "openapi",
        "song-include",
        "smart-table-csv",
        "smart-table-sheet",
    }
)
_FILE_OPTION_DIRECTIVES = frozenset(
    {
        "csv-table",
        "csv-table-with-total",
        "raw",
        "d2",
        "smart-table",
        "smart-table-csv",
        "smart-table-sheet",
        "roadmap",
        "dynacsv",
        "exceltable",
        "excel-table",
        "openapi",
        "secops-table",
        "secops-view",
        "secops-summary",
        "secops-matrix",
        "secops-top-actions",
        "secops-app-health",
    }
)
_ASSET_OPTION_KEYS = frozenset(
    {"file", "source", "inventory", "advisories", "remediations", "data", "spec"}
)


def _resolve_asset_candidates(srcdir: Path, referencing_file: Path, raw_path: str) -> list[Path]:
    clean = raw_path.strip().strip("'\"")
    if not clean or "://" in clean or clean.startswith("data:"):
        return []
    if clean.startswith("/"):
        rel = clean.lstrip("/")
        base_target = srcdir / rel
    else:
        base_target = referencing_file.parent / clean

    resolved_src = srcdir.resolve()
    matches: list[Path] = []

    if clean.endswith(".*") or "*" in clean or "?" in clean:
        parent = base_target.parent.resolve()
        pat = base_target.name
        if parent.is_dir():
            for child in sorted(parent.iterdir()):
                if child.is_file() and fnmatch.fnmatch(child.name, pat):
                    try:
                        child.resolve().relative_to(resolved_src)
                        matches.append(child.resolve())
                    except ValueError:
                        pass
        return matches

    resolved_cand = base_target.resolve()
    try:
        resolved_cand.relative_to(resolved_src)
    except ValueError:
        return []

    if resolved_cand.is_file():
        matches.append(resolved_cand)
    elif resolved_cand.is_dir():
        for child in sorted(resolved_cand.rglob("*")):
            if child.is_file():
                matches.append(child.resolve())
    return matches


def _add_light_dark_companions(asset_path: Path, srcdir: Path, collected: set[Path]) -> None:
    stem = asset_path.stem
    suffix = asset_path.suffix
    parent = asset_path.parent
    for tag in ("_dark", "-dark", "_light", "-light"):
        cand = (parent / f"{stem}{tag}{suffix}").resolve()
        if cand.is_file():
            try:
                cand.relative_to(srcdir)
                collected.add(cand)
            except ValueError:
                pass


def _scan_text_for_assets(
    srcdir: Path,
    docname: str,
    file_path: Path,
    text: str,
    collected: set[Path],
    visited_includes: set[Path],
) -> None:
    lines = text.splitlines()
    is_myst = file_path.suffix.lower() in {".md", ".markdown"}
    active_dir: str | None = None
    active_indent: int = 0
    in_code_indent: int | None = None

    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())

        if in_code_indent is not None:
            if stripped and indent <= in_code_indent:
                in_code_indent = None
            else:
                continue

        if active_dir is not None and stripped and indent <= active_indent:
            active_dir = None

        if active_dir in _FILE_OPTION_DIRECTIVES:
            om = _OPTION_RE.match(line)
            if om and om.group(1).lower() in _ASSET_OPTION_KEYS:
                raw_val = om.group(2).strip()
                for resolved in _resolve_asset_candidates(srcdir, file_path, raw_val):
                    collected.add(resolved)
                    _add_light_dark_companions(resolved, srcdir, collected)
                continue

        dm = _DIRECTIVE_RE.match(line)
        if dm:
            d_indent = len(dm.group(1))
            d_name = dm.group(2).lower()
            d_arg = dm.group(3).strip()
            if d_name in {"code-block", "code", "sourcecode", "parsed-literal"}:
                in_code_indent = d_indent
                continue
            active_dir = d_name
            active_indent = d_indent
            if d_name in _POSITIONAL_ASSET_DIRECTIVES and d_arg:
                for resolved in _resolve_asset_candidates(srcdir, file_path, d_arg):
                    collected.add(resolved)
                    _add_light_dark_companions(resolved, srcdir, collected)
                    if (
                        d_name == "include"
                        and resolved not in visited_includes
                        and resolved.is_file()
                    ):
                        visited_includes.add(resolved)
                        try:
                            inc_text = resolved.read_text(encoding="utf-8-sig")
                            _scan_text_for_assets(
                                srcdir, docname, resolved, inc_text, collected, visited_includes
                            )
                        except OSError:
                            pass
            continue

        if is_myst:
            mm = _MYST_FENCE_RE.match(line)
            if mm:
                d_name = mm.group(3).lower()
                d_arg = mm.group(4).strip()
                active_dir = d_name
                active_indent = len(mm.group(1))
                if d_name in _POSITIONAL_ASSET_DIRECTIVES and d_arg:
                    for resolved in _resolve_asset_candidates(srcdir, file_path, d_arg):
                        collected.add(resolved)
                        _add_light_dark_companions(resolved, srcdir, collected)
                continue

        for dl in _extract_inline_downloads(line, docname, "", lineno, is_myst=is_myst):
            for resolved in _resolve_asset_candidates(srcdir, file_path, dl.raw_path):
                collected.add(resolved)
                _add_light_dark_companions(resolved, srcdir, collected)


def _collect_conf_assets(
    srcdir: Path,
    index: KBIndex,
    kept_texts: dict[str, tuple[Path, str]],
    collected: set[Path],
) -> None:
    meta = index.conf_meta
    for dir_key in ("html_static_path", "templates_path", "html_extra_path"):
        for rel_dir in meta.get(dir_key, []) or []:
            dpath = (srcdir / str(rel_dir)).resolve()
            if dpath.is_dir():
                for child in dpath.rglob("*"):
                    if child.is_file():
                        collected.add(child.resolve())

    for bib in meta.get("bibtex_bibfiles", []) or []:
        bpath = (srcdir / str(bib)).resolve()
        if bpath.is_file():
            collected.add(bpath)

    xlink_dir = str(meta.get("xlink_directory") or "xlinks")
    xdir_path = (srcdir / xlink_dir).resolve()
    if xdir_path.is_dir():
        for xf in xdir_path.rglob("*.xlink"):
            if xf.is_file():
                collected.add(xf.resolve())

    def _walk_mapping_paths(obj: Any) -> None:
        if isinstance(obj, str) and obj and "://" not in obj:
            cand = (srcdir / obj).resolve()
            if cand.is_file():
                collected.add(cand)
                _add_light_dark_companions(cand, srcdir, collected)
        elif isinstance(obj, dict):
            for val in obj.values():
                _walk_mapping_paths(val)
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                _walk_mapping_paths(item)

    _walk_mapping_paths(meta.get("doxtr_title_page"))
    _walk_mapping_paths(meta.get("doxtr_parts"))
    _walk_mapping_paths(meta.get("doxtr_period_calendars"))

    if any(".. doto" in text for _, text in kept_texts.values()):
        doto_rel = str(meta.get("doto_json_file") or ".doto/tasks.json")
        for base in (srcdir, srcdir.parent):
            cand = (base / doto_rel).resolve()
            if cand.is_file():
                try:
                    cand.relative_to(srcdir)
                    collected.add(cand)
                except ValueError:
                    pass


def _collect_sphinx_deps(
    srcdir: Path,
    slice_config_path: Path,
    kept_docnames: set[str],
    collected: set[Path],
) -> list[str]:
    warnings: list[str] = []
    resolved_src = srcdir.resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="doxtr-slice-deps-") as tmp:
            tmp_path = Path(tmp)
            confdir = create_conf_shim(resolved_src, tmp_path / "conf")
            outdir = tmp_path / "out"
            doctreedir = tmp_path / "doctrees"
            status_io = io.StringIO()
            warn_io = io.StringIO()
            app = Sphinx(
                srcdir=str(resolved_src),
                confdir=str(confdir),
                outdir=str(outdir),
                doctreedir=str(doctreedir),
                buildername="dummy",
                confoverrides={"slice_config": str(slice_config_path.resolve())},
                status=status_io,
                warning=warn_io,
            )
            app.build(force_all=True)

            env = app.env
            for img_rel in getattr(env, "images", {}):
                p = (resolved_src / str(img_rel)).resolve()
                if p.is_file():
                    collected.add(p)
                    _add_light_dark_companions(p, resolved_src, collected)

            for dl_rel in getattr(env, "dlfiles", {}):
                p = (resolved_src / str(dl_rel)).resolve()
                if p.is_file():
                    collected.add(p)

            deps_map = getattr(env, "dependencies", {})
            for docname in kept_docnames:
                for dep_rel in deps_map.get(docname, ()):
                    dep_str = str(dep_rel)
                    p = (
                        Path(dep_str).resolve()
                        if os.path.isabs(dep_str)
                        else (resolved_src / posixpath.normpath(dep_str)).resolve()
                    )
                    if p.is_file():
                        try:
                            p.relative_to(resolved_src)
                            collected.add(p)
                        except ValueError:
                            pass
    except Exception as exc:
        warnings.append(f"Sphinx dependency scan fell back to static analysis: {exc}")
    return warnings


def collect_export_assets(
    srcdir: Path,
    kept_sources: dict[str, tuple[Path, str]],
    index: KBIndex,
    *,
    slice_config_path: Path | None = None,
    use_sphinx_deps: bool = True,
) -> tuple[set[Path], list[str]]:
    """Collect all asset paths under *srcdir* required by *kept_sources*."""
    resolved_src = srcdir.resolve()
    collected: set[Path] = set()
    visited_includes: set[Path] = set()
    warnings: list[str] = []

    for docname, (src_path, sliced_text) in kept_sources.items():
        _scan_text_for_assets(
            resolved_src,
            docname,
            src_path,
            sliced_text,
            collected,
            visited_includes,
        )

    _collect_conf_assets(resolved_src, index, kept_sources, collected)

    if use_sphinx_deps and slice_config_path is not None and slice_config_path.is_file():
        dep_warnings = _collect_sphinx_deps(
            resolved_src,
            slice_config_path,
            set(kept_sources.keys()),
            collected,
        )
        warnings.extend(dep_warnings)

    # Exclude source doc files themselves (they are written from sliced text separately).
    kept_doc_paths = {p.resolve() for p, _ in kept_sources.values()}
    all_kb_doc_paths = {d.source_path.resolve() for d in index.docs.values()}
    final_assets = {p for p in collected if p not in kept_doc_paths and p not in all_kb_doc_paths}
    return final_assets, warnings
