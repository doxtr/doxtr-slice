"""Fast AST/structural knowledge-base indexer for reStructuredText and MyST Markdown."""

from __future__ import annotations

import ast
import fnmatch
import posixpath
import re
import unicodedata
from pathlib import Path
from typing import Any

from docutils import nodes

from doxtr_slice.models import AssetRef, DocNode, KBIndex, RefEdge, SectionNode

_RST_ADORNMENT_CHARS = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
_DEFAULT_EXCLUDES = (
    "_build",
    "_build/**",
    "build",
    "build/**",
    "_static",
    "_static/**",
    "_templates",
    "_templates/**",
    ".git",
    ".git/**",
    ".venv",
    ".venv/**",
    "slices",
    "slices/**",
    ".doxtr-slices",
    ".doxtr-slices/**",
    "master-repo",
    "master-repo/**",
)

_EXPLICIT_LABEL_RE = re.compile(r"^\.\.\s+_([^:\s][^:]*):\s*$")
_MYST_TARGET_RE = re.compile(r"^\(([A-Za-z0-9_.:-]+)\)=\s*$")
_DIRECTIVE_RE = re.compile(
    r"^(\s*(?:(?:[*+-]|\d+\.)\s+(?:-\s+)?)?)\.\.\s+([A-Za-z0-9_.:-]+)::\s*(.*)$"
)
_OPTION_RE = re.compile(r"^\s+:([A-Za-z0-9_.-]+):\s*(.*)$")
_MYST_OPTION_RE = re.compile(r"^\s*:([A-Za-z0-9_.-]+):\s*(.*)$")
_ROLE_RE = re.compile(r":(?:([A-Za-z0-9_-]+):)?(ref|doc|numref|term|download):`([^`]+)`")
_MYST_ROLE_RE = re.compile(r"\{(ref|doc|numref|term|download)\}`([^`]+)`")
_XLINK_SUB_RE = re.compile(r"\|xlink-(ref|term)-([a-z0-9-]+?)(-full)?\|")
_EXPLICIT_TEXT_TARGET_RE = re.compile(r"^(.+?)\s*<([^<>]+)>$")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_MYST_ATX_RE = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+\s*)?$")
_MYST_FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,}|:{3,})(.*)$")
_RST_INTERNAL_BACKTICK_RE = re.compile(r"(?<!`)`([^`<>]+)`_(?!_)")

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
    {
        "file",
        "source",
        "inventory",
        "advisories",
        "remediations",
        "data",
        "spec",
    }
)


def slugify(text: str) -> str:
    """Normalize a heading or target into a ``doxtr-xlink``-compatible ASCII slug."""
    normalized = unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode("utf-8")
    return re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")


def make_docutils_id(text: str) -> str:
    """Compute Docutils' canonical section identifier for *text*."""
    return str(nodes.make_id(text))


def _strip_rst_inline_markup(text: str) -> str:
    cleaned = re.sub(r"``([^`]+)``", r"\1", text)
    cleaned = re.sub(r"`([^`<]+?)\s*<[^>]+>`_", r"\1", cleaned)
    cleaned = re.sub(r":([A-Za-z0-9_:-]+):`([^`]+)`", r"\2", cleaned)
    cleaned = re.sub(r"[*_`]", "", cleaned)
    return cleaned.strip()


def _safe_eval_ast(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except Exception:
        return None


def parse_conf_py_metadata(conf_path: Path) -> dict[str, Any]:
    """Safely extract literal Sphinx settings from ``conf.py`` using AST inspection."""
    meta: dict[str, Any] = {
        "root_doc": "index",
        "source_suffix": [".rst"],
        "exclude_patterns": [],
        "extensions": [],
        "latex_toplevel_sectioning": "",
        "html_static_path": [],
        "templates_path": [],
        "html_extra_path": [],
        "bibtex_bibfiles": [],
        "xlink_directory": "xlinks",
        "doxtr_title_page": {},
        "doxtr_parts": {},
        "doxtr_period_calendars": {},
        "doto_json_file": ".doto/tasks.json",
        "has_doxtr_slice": False,
    }
    if not conf_path.is_file():
        return meta

    try:
        tree = ast.parse(conf_path.read_text(encoding="utf-8-sig"), filename=str(conf_path))
    except (OSError, SyntaxError):
        return meta

    list_keys = {
        "exclude_patterns",
        "extensions",
        "html_static_path",
        "templates_path",
        "html_extra_path",
        "bibtex_bibfiles",
    }

    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.Assign):
            val = _safe_eval_ast(stmt.value)
            if val is None and isinstance(stmt.value, ast.List):
                # Extract literal string elements even if some items are unpacked vars.
                items = [
                    elem_val
                    for elem in stmt.value.elts
                    if isinstance((elem_val := _safe_eval_ast(elem)), str)
                ]
                if items:
                    val = items
            if val is None:
                continue
            for target in stmt.targets:
                if not isinstance(target, ast.Name):
                    continue
                name = target.id
                if name in {"root_doc", "master_doc"} and isinstance(val, str):
                    meta["root_doc"] = val
                elif name == "source_suffix":
                    if isinstance(val, str):
                        meta["source_suffix"] = [val]
                    elif isinstance(val, (list, tuple)):
                        meta["source_suffix"] = [str(x) for x in val if isinstance(x, str)]
                    elif isinstance(val, dict):
                        meta["source_suffix"] = [str(k) for k in val if isinstance(k, str)]
                elif name in list_keys and isinstance(val, (list, tuple)):
                    meta[name] = [str(x) for x in val if isinstance(x, str)]
                elif name in {"latex_toplevel_sectioning", "xlink_directory", "doto_json_file"}:
                    if isinstance(val, str):
                        meta[name] = val
                elif name in {"doxtr_title_page", "doxtr_parts", "doxtr_period_calendars"}:
                    if isinstance(val, dict):
                        meta[name] = val
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value:
            name = stmt.target.id
            val = _safe_eval_ast(stmt.value)
            if val is None and isinstance(stmt.value, ast.List):
                items = [
                    elem_val
                    for elem in stmt.value.elts
                    if isinstance((elem_val := _safe_eval_ast(elem)), str)
                ]
                if items:
                    val = items
            if val is not None and name in list_keys and isinstance(val, (list, tuple)):
                meta[name] = [str(x) for x in val if isinstance(x, str)]
        elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
            if stmt.target.id in list_keys and isinstance(stmt.op, ast.Add):
                val = _safe_eval_ast(stmt.value)
                if isinstance(val, (list, tuple)):
                    meta[stmt.target.id].extend(str(x) for x in val if isinstance(x, str))
        elif isinstance(stmt, ast.Call) and isinstance(stmt.func, ast.Attribute):
            if (
                isinstance(stmt.func.value, ast.Name)
                and stmt.func.value.id in list_keys
                and stmt.func.attr in {"append", "extend"}
                and stmt.args
            ):
                val = _safe_eval_ast(stmt.args[0])
                if stmt.func.attr == "append" and isinstance(val, str):
                    meta[stmt.func.value.id].append(val)
                elif stmt.func.attr == "extend" and isinstance(val, (list, tuple)):
                    meta[stmt.func.value.id].extend(str(x) for x in val if isinstance(x, str))

    exts = set(meta["extensions"])
    if ("myst_parser" in exts or "myst_nb" in exts) and ".md" not in meta["source_suffix"]:
        meta["source_suffix"].append(".md")
    meta["has_doxtr_slice"] = "doxtr_slice" in exts
    return meta


def _is_excluded(rel_posix: str, patterns: tuple[str, ...]) -> bool:
    parts = rel_posix.split("/")
    for pat in patterns:
        clean_pat = pat.strip("/")
        if not clean_pat:
            continue
        if fnmatch.fnmatch(rel_posix, clean_pat):
            return True
        if any(fnmatch.fnmatch(part, clean_pat) for part in parts):
            return True
        if rel_posix.startswith(f"{clean_pat}/"):
            return True
    return False


def _resolve_doc_target(raw_target: str, current_doc: str) -> str:
    target = raw_target.strip()
    if target.startswith("/"):
        norm = target.lstrip("/")
    elif "/" in current_doc:
        parent = posixpath.dirname(current_doc)
        norm = posixpath.normpath(posixpath.join(parent, target))
    else:
        norm = posixpath.normpath(target)
    for ext in (".rst", ".md"):
        if norm.endswith(ext):
            norm = norm[: -len(ext)]
            break
    return norm


def _expand_toctree_entry(
    raw_entry: str,
    current_doc: str,
    *,
    is_glob: bool,
    known_docnames: set[str],
) -> list[str]:
    text = raw_entry.strip()
    if not text:
        return []
    match = _EXPLICIT_TEXT_TARGET_RE.match(text)
    target = match.group(2).strip() if match else text
    if "://" in target or target == "self":
        return []
    if is_glob and any(ch in target for ch in ("*", "?", "[")):
        if target.startswith("/"):
            glob_pat = target.lstrip("/")
        elif "/" in current_doc:
            glob_pat = posixpath.normpath(posixpath.join(posixpath.dirname(current_doc), target))
        else:
            glob_pat = posixpath.normpath(target)
        matched = sorted(
            doc for doc in known_docnames if doc != current_doc and fnmatch.fnmatch(doc, glob_pat)
        )
        return matched
    return [_resolve_doc_target(target, current_doc)]


def _is_rst_adornment_line(line: str) -> str | None:
    """Return the adornment char if *line* is a column-0 valid RST section rule."""
    if not line or line[0].isspace():
        return None
    stripped = line.rstrip()
    if len(stripped) < 2:
        return None
    ch = stripped[0]
    if ch not in _RST_ADORNMENT_CHARS:
        return None
    if any(c != ch for c in stripped):
        return None
    return ch


def _extract_inline_refs(
    line: str,
    docname: str,
    section_path: str,
    lineno: int,
    *,
    is_myst: bool = False,
) -> list[RefEdge]:
    refs: list[RefEdge] = []
    for match in _ROLE_RE.finditer(line):
        reftype = match.group(2)
        if reftype == "download":
            continue
        raw_val = match.group(3).strip()
        exp_match = _EXPLICIT_TEXT_TARGET_RE.match(raw_val)
        if exp_match:
            explicit_text = exp_match.group(1).strip()
            target = exp_match.group(2).strip()
        else:
            explicit_text = ""
            target = raw_val
        if reftype == "doc":
            target = _resolve_doc_target(target, docname)
        refs.append(
            RefEdge(
                source_doc=docname,
                source_section_path=section_path,
                line=lineno,
                reftype=reftype,
                reftarget=target,
                explicit_text=explicit_text,
            )
        )
    if is_myst:
        for match in _MYST_ROLE_RE.finditer(line):
            reftype = match.group(1)
            if reftype == "download":
                continue
            raw_val = match.group(2).strip()
            exp_match = _EXPLICIT_TEXT_TARGET_RE.match(raw_val)
            if exp_match:
                explicit_text = exp_match.group(1).strip()
                target = exp_match.group(2).strip()
            else:
                explicit_text = ""
                target = raw_val
            if reftype == "doc":
                target = _resolve_doc_target(target, docname)
            refs.append(
                RefEdge(
                    source_doc=docname,
                    source_section_path=section_path,
                    line=lineno,
                    reftype=reftype,
                    reftarget=target,
                    explicit_text=explicit_text,
                )
            )
    for match in _XLINK_SUB_RE.finditer(line):
        kind = match.group(1)
        slug = match.group(2)
        refs.append(
            RefEdge(
                source_doc=docname,
                source_section_path=section_path,
                line=lineno,
                reftype="term" if kind == "term" else "ref",
                reftarget=slug,
                explicit_text="",
            )
        )
    if not is_myst:
        for match in _RST_INTERNAL_BACKTICK_RE.finditer(line):
            raw_label = match.group(1).strip()
            if not raw_label:
                continue
            refs.append(
                RefEdge(
                    source_doc=docname,
                    source_section_path=section_path,
                    line=lineno,
                    reftype="ref",
                    reftarget=slugify(raw_label) or raw_label,
                    explicit_text=raw_label,
                )
            )
    return refs


def _extract_inline_downloads(
    line: str,
    docname: str,
    section_path: str,
    lineno: int,
    *,
    is_myst: bool = False,
) -> list[AssetRef]:
    assets: list[AssetRef] = []
    for match in _ROLE_RE.finditer(line):
        if match.group(2) != "download":
            continue
        raw_val = match.group(3).strip()
        exp_match = _EXPLICIT_TEXT_TARGET_RE.match(raw_val)
        target = exp_match.group(2).strip() if exp_match else raw_val
        if "://" not in target and target:
            assets.append(AssetRef(docname, section_path, lineno, "download", target))
    if is_myst:
        for match in _MYST_ROLE_RE.finditer(line):
            if match.group(1) != "download":
                continue
            raw_val = match.group(2).strip()
            exp_match = _EXPLICIT_TEXT_TARGET_RE.match(raw_val)
            target = exp_match.group(2).strip() if exp_match else raw_val
            if "://" not in target and target:
                assets.append(AssetRef(docname, section_path, lineno, "download", target))
        for match in _MD_IMAGE_RE.finditer(line):
            raw_path = match.group(1).strip()
            if raw_path and "://" not in raw_path and not raw_path.startswith("data:"):
                assets.append(AssetRef(docname, section_path, lineno, "myst-image", raw_path))
    return assets


class _MutableSection:
    def __init__(
        self,
        *,
        sec_id: str,
        slug: str,
        title: str,
        level: int,
        path: str,
        labels: list[str],
        start_line: int,
    ) -> None:
        self.id = sec_id
        self.slug = slug
        self.title = title
        self.level = level
        self.path = path
        self.labels = labels
        self.start_line = start_line
        self.end_line = start_line
        self.children: list[_MutableSection] = []
        self.assets: list[AssetRef] = []
        self.outgoing_refs: list[RefEdge] = []

    def freeze(self) -> SectionNode:
        return SectionNode(
            id=self.id,
            slug=self.slug,
            title=self.title,
            level=self.level,
            path=self.path,
            labels=tuple(self.labels),
            start_line=self.start_line,
            end_line=self.end_line,
            children=tuple(c.freeze() for c in self.children),
            assets=tuple(self.assets),
            outgoing_refs=tuple(self.outgoing_refs),
        )


def _finalize_sections(flat: list[_MutableSection], total_lines: int) -> tuple[SectionNode, ...]:
    if not flat:
        return ()
    for idx, sec in enumerate(flat):
        end_line = total_lines
        for nxt in flat[idx + 1 :]:
            if nxt.level <= sec.level:
                end_line = nxt.start_line - 1
                break
        sec.end_line = max(sec.start_line, end_line)

    roots: list[_MutableSection] = []
    stack: list[_MutableSection] = []
    for sec in flat:
        while stack and stack[-1].level >= sec.level:
            stack.pop()
        if stack:
            sec.path = f"{stack[-1].path}/{sec.slug}" if sec.slug else stack[-1].path
            stack[-1].children.append(sec)
        else:
            sec.path = sec.slug
            roots.append(sec)
        stack.append(sec)
    return tuple(r.freeze() for r in roots)


def _attach_to_current(
    stack: list[_MutableSection],
    doc_assets: list[AssetRef],
    doc_refs: list[RefEdge],
    assets: list[AssetRef],
    refs: list[RefEdge],
) -> None:
    doc_assets.extend(assets)
    doc_refs.extend(refs)
    if stack:
        stack[-1].assets.extend(assets)
        stack[-1].outgoing_refs.extend(refs)


def _parse_rst_file(path: Path, docname: str, known_docnames: set[str]) -> DocNode:
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    total_lines = len(lines)

    style_to_level: dict[tuple[str, bool], int] = {}
    flat_sections: list[_MutableSection] = []
    stack_view: list[_MutableSection] = []
    doc_labels: list[str] = []
    doc_assets: list[AssetRef] = []
    doc_refs: list[RefEdge] = []
    toctree_entries: list[str] = []

    pending_labels: list[str] = []
    pending_start_line: int | None = None

    in_literal_indent: int | None = None
    active_directive: str | None = None
    active_directive_indent: int = 0
    toctree_is_glob = False
    toctree_in_body = False

    def _flush_pending_to_enclosing() -> None:
        nonlocal pending_labels, pending_start_line
        if pending_labels:
            doc_labels.extend(pending_labels)
            if stack_view:
                stack_view[-1].labels.extend(pending_labels)
            pending_labels = []
        pending_start_line = None

    def _flush_myst_pending() -> None:
        nonlocal pending_labels, pending_start_line
        if pending_labels:
            doc_labels.extend(pending_labels)
            if stack_view:
                stack_view[-1].labels.extend(pending_labels)
            pending_labels = []
        pending_start_line = None

    def _current_sec_path() -> str:
        return stack_view[-1].path if stack_view else ""

    def _record_section(title_raw: str, style_key: tuple[str, bool], heading_lineno: int) -> None:
        nonlocal pending_labels, pending_start_line
        if style_key not in style_to_level:
            style_to_level[style_key] = len(style_to_level) + 1
        level = style_to_level[style_key]
        title = _strip_rst_inline_markup(title_raw)
        sec_slug = slugify(title) or make_docutils_id(title) or f"section-{heading_lineno}"
        sec_id = make_docutils_id(title) or sec_slug

        while stack_view and stack_view[-1].level >= level:
            stack_view.pop()
        parent_path = stack_view[-1].path if stack_view else ""
        path_str = f"{parent_path}/{sec_slug}" if parent_path else sec_slug

        start_ln = pending_start_line if pending_start_line is not None else heading_lineno
        sec = _MutableSection(
            sec_id=sec_id,
            slug=sec_slug,
            title=title,
            level=level,
            path=path_str,
            labels=list(pending_labels),
            start_line=start_ln,
        )
        doc_labels.extend(pending_labels)
        pending_labels = []
        pending_start_line = None
        flat_sections.append(sec)
        stack_view.append(sec)

    i = 0
    while i < total_lines:
        lineno = i + 1
        line = lines[i]
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())

        # Exit active directive block when a non-empty line returns to <= directive indent.
        if active_directive is not None:
            if stripped and indent <= active_directive_indent:
                active_directive = None
                toctree_is_glob = False
                toctree_in_body = False

        # Exit literal/code block when a non-empty line returns to <= literal indent.
        if in_literal_indent is not None:
            if stripped and indent <= in_literal_indent:
                in_literal_indent = None
            else:
                i += 1
                continue

        # Handle active directive body (options & toctree entries).
        if active_directive is not None:
            if active_directive == "toctree":
                if not stripped:
                    toctree_in_body = True
                    i += 1
                    continue
                opt_m = _OPTION_RE.match(line)
                if opt_m and not toctree_in_body:
                    if opt_m.group(1) == "glob":
                        toctree_is_glob = True
                    i += 1
                    continue
                toctree_in_body = True
                for entry in _expand_toctree_entry(
                    stripped, docname, is_glob=toctree_is_glob, known_docnames=known_docnames
                ):
                    if entry not in toctree_entries:
                        toctree_entries.append(entry)
                i += 1
                continue

            if active_directive in _FILE_OPTION_DIRECTIVES:
                opt_m = _OPTION_RE.match(line)
                if opt_m and opt_m.group(1).lower() in _ASSET_OPTION_KEYS:
                    raw_asset = opt_m.group(2).strip()
                    if raw_asset and "://" not in raw_asset:
                        _attach_to_current(
                            stack_view,
                            doc_assets,
                            doc_refs,
                            [
                                AssetRef(
                                    docname,
                                    _current_sec_path(),
                                    lineno,
                                    active_directive,
                                    raw_asset,
                                )
                            ],
                            [],
                        )

        # Check explicit RST label: `.. _name:`
        label_m = _EXPLICIT_LABEL_RE.match(line)
        if label_m:
            lbl = label_m.group(1).strip()
            if pending_start_line is None:
                pending_start_line = lineno
            pending_labels.append(lbl)
            i += 1
            continue

        # Attach `.. index::` lines immediately preceding a heading to its start_line.
        if line.startswith(".. index::"):
            if pending_start_line is None:
                pending_start_line = lineno
            i += 1
            continue

        # Check RST directive line (`.. directive:: arg`).
        dir_m = _DIRECTIVE_RE.match(line)
        if dir_m:
            dir_indent = len(dir_m.group(1))
            dir_name = dir_m.group(2).lower()
            dir_arg = dir_m.group(3).strip()

            if dir_name in {
                "code-block",
                "code",
                "sourcecode",
                "parsed-literal",
                "highlight",
                "song",
                "chord-line",
            }:
                in_literal_indent = dir_indent
                _flush_pending_to_enclosing()
                i += 1
                continue

            active_directive = dir_name
            active_directive_indent = dir_indent
            toctree_is_glob = False
            toctree_in_body = False

            if dir_name in _POSITIONAL_ASSET_DIRECTIVES and dir_arg and "://" not in dir_arg:
                _attach_to_current(
                    stack_view,
                    doc_assets,
                    doc_refs,
                    [AssetRef(docname, _current_sec_path(), lineno, dir_name, dir_arg)],
                    [],
                )
            elif dir_arg:
                sec_p = _current_sec_path()
                _attach_to_current(
                    stack_view,
                    doc_assets,
                    doc_refs,
                    _extract_inline_downloads(dir_arg, docname, sec_p, lineno),
                    _extract_inline_refs(dir_arg, docname, sec_p, lineno),
                )
            _flush_pending_to_enclosing()
            i += 1
            continue

        # Check indented literal block starter (`::` at end of line, not a directive).
        if stripped.endswith("::") and not line.lstrip().startswith(".. "):
            in_literal_indent = indent
            # Still extract inline refs/downloads from the paragraph line itself!
            sec_p = _current_sec_path()
            _attach_to_current(
                stack_view,
                doc_assets,
                doc_refs,
                _extract_inline_downloads(line, docname, sec_p, lineno),
                _extract_inline_refs(line, docname, sec_p, lineno),
            )
            _flush_pending_to_enclosing()
            i += 1
            continue

        # Check comment block at col 0 (`.. ` or `..` alone, not a directive/target/footnote).
        if (
            indent == 0
            and (line == ".." or line.startswith(".. "))
            and not re.match(r"^\.\.\s+\[[^\]]+\]", line)
        ):
            in_literal_indent = 0
            _flush_pending_to_enclosing()
            i += 1
            continue

        # Check RST overline + title + underline section heading (col 0).
        if indent == 0 and i + 2 < total_lines:
            over_ch = _is_rst_adornment_line(line)
            if over_ch is not None:
                title_line = lines[i + 1]
                under_ch = _is_rst_adornment_line(lines[i + 2])
                if (
                    under_ch == over_ch
                    and title_line.strip()
                    and not title_line[0].isspace()
                    and len(line.rstrip()) >= len(title_line.rstrip())
                    and len(lines[i + 2].rstrip()) >= len(title_line.rstrip())
                ):
                    _record_section(title_line.strip(), (over_ch, True), lineno)
                    i += 3
                    continue

        # Check RST underline-only section heading (col 0).
        if (
            indent == 0
            and stripped
            and i + 1 < total_lines
            and not line.startswith((".. ", "- ", "* ", "+ ", "|", ">"))
        ):
            under_ch = _is_rst_adornment_line(lines[i + 1])
            if under_ch is not None and len(lines[i + 1].rstrip()) >= min(len(line.rstrip()), 2):
                _record_section(stripped, (under_ch, False), lineno)
                i += 2
                continue

        if stripped:
            _flush_pending_to_enclosing()

        sec_p = _current_sec_path()
        _attach_to_current(
            stack_view,
            doc_assets,
            doc_refs,
            _extract_inline_downloads(line, docname, sec_p, lineno),
            _extract_inline_refs(line, docname, sec_p, lineno),
        )
        i += 1

    _flush_pending_to_enclosing()
    sections = _finalize_sections(flat_sections, total_lines)
    doc_title = sections[0].title if sections else docname.split("/")[-1].replace("-", " ").title()
    return DocNode(
        docname=docname,
        source_path=path,
        title=doc_title,
        suffix=path.suffix,
        toctree_entries=tuple(toctree_entries),
        sections=sections,
        labels=tuple(dict.fromkeys(doc_labels)),
        assets=tuple(doc_assets),
        outgoing_refs=tuple(doc_refs),
    )


def _parse_myst_file(path: Path, docname: str, known_docnames: set[str]) -> DocNode:
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    total_lines = len(lines)

    flat_sections: list[_MutableSection] = []
    stack_view: list[_MutableSection] = []
    doc_labels: list[str] = []
    doc_assets: list[AssetRef] = []
    doc_refs: list[RefEdge] = []
    toctree_entries: list[str] = []

    pending_labels: list[str] = []
    pending_start_line: int | None = None

    i = 0
    # Skip YAML frontmatter at top of MyST file.
    if total_lines >= 3 and lines[0].strip() == "---":
        for j in range(1, total_lines):
            if lines[j].strip() in {"---", "..."}:
                i = j + 1
                break

    fence_char: str | None = None
    fence_len: int = 0
    fence_directive: str | None = None
    toctree_is_glob = False
    toctree_in_body = False

    def _flush_pending_to_enclosing() -> None:
        nonlocal pending_labels, pending_start_line
        if pending_labels:
            doc_labels.extend(pending_labels)
            if stack_view:
                stack_view[-1].labels.extend(pending_labels)
            pending_labels = []
        pending_start_line = None

    def _flush_myst_pending() -> None:
        nonlocal pending_labels, pending_start_line
        if pending_labels:
            doc_labels.extend(pending_labels)
            if stack_view:
                stack_view[-1].labels.extend(pending_labels)
            pending_labels = []
        pending_start_line = None

    def _current_sec_path() -> str:
        return stack_view[-1].path if stack_view else ""

    def _record_section(title_raw: str, level: int, heading_lineno: int) -> None:
        nonlocal pending_labels, pending_start_line
        title = _strip_rst_inline_markup(title_raw)
        sec_slug = slugify(title) or make_docutils_id(title) or f"section-{heading_lineno}"
        sec_id = make_docutils_id(title) or sec_slug

        while stack_view and stack_view[-1].level >= level:
            stack_view.pop()
        parent_path = stack_view[-1].path if stack_view else ""
        path_str = f"{parent_path}/{sec_slug}" if parent_path else sec_slug

        start_ln = pending_start_line if pending_start_line is not None else heading_lineno
        sec = _MutableSection(
            sec_id=sec_id,
            slug=sec_slug,
            title=title,
            level=level,
            path=path_str,
            labels=list(pending_labels),
            start_line=start_ln,
        )
        doc_labels.extend(pending_labels)
        pending_labels = []
        pending_start_line = None
        flat_sections.append(sec)
        stack_view.append(sec)

    while i < total_lines:
        lineno = i + 1
        line = lines[i]
        stripped = line.strip()

        fence_m = _MYST_FENCE_RE.match(line)
        if fence_char is None and fence_m:
            marker = fence_m.group(2)
            rest = fence_m.group(3).strip()
            fence_char = marker[0]
            fence_len = len(marker)
            dir_m = re.match(r"^\{([A-Za-z0-9_.:-]+)\}\s*(.*)$", rest)
            fence_directive = dir_m.group(1).lower() if dir_m else None
            toctree_is_glob = False
            toctree_in_body = False
            if dir_m and fence_directive in _POSITIONAL_ASSET_DIRECTIVES:
                arg = dir_m.group(2).strip()
                if arg and "://" not in arg:
                    _attach_to_current(
                        stack_view,
                        doc_assets,
                        doc_refs,
                        [AssetRef(docname, _current_sec_path(), lineno, fence_directive, arg)],
                        [],
                    )
            _flush_myst_pending()
            i += 1
            continue

        if fence_char is not None:
            if fence_m and fence_m.group(2)[0] == fence_char and len(fence_m.group(2)) >= fence_len:
                if not fence_m.group(3).strip():
                    fence_char = None
                    fence_len = 0
                    fence_directive = None
                    toctree_is_glob = False
                    toctree_in_body = False
                    i += 1
                    continue

            if fence_directive == "toctree":
                if not stripped or stripped == "---":
                    toctree_in_body = True
                    i += 1
                    continue
                opt_m = _MYST_OPTION_RE.match(line)
                if opt_m and not toctree_in_body:
                    if opt_m.group(1) == "glob":
                        toctree_is_glob = True
                    i += 1
                    continue
                if re.match(r"^[A-Za-z0-9_-]+:\s*", stripped) and not toctree_in_body:
                    if stripped.startswith("glob:"):
                        toctree_is_glob = True
                    i += 1
                    continue
                toctree_in_body = True
                for entry in _expand_toctree_entry(
                    stripped, docname, is_glob=toctree_is_glob, known_docnames=known_docnames
                ):
                    if entry not in toctree_entries:
                        toctree_entries.append(entry)
            elif fence_directive in _FILE_OPTION_DIRECTIVES:
                opt_m = _MYST_OPTION_RE.match(line)
                if opt_m and opt_m.group(1).lower() in _ASSET_OPTION_KEYS:
                    raw_asset = opt_m.group(2).strip()
                    if raw_asset and "://" not in raw_asset:
                        _attach_to_current(
                            stack_view,
                            doc_assets,
                            doc_refs,
                            [
                                AssetRef(
                                    docname, _current_sec_path(), lineno, fence_directive, raw_asset
                                )
                            ],
                            [],
                        )
            i += 1
            continue

        # MyST target `(my-label)=`
        tgt_m = _MYST_TARGET_RE.match(stripped)
        if tgt_m:
            if pending_start_line is None:
                pending_start_line = lineno
            pending_labels.append(tgt_m.group(1))
            i += 1
            continue

        # ATX heading `# Title`
        atx_m = _MYST_ATX_RE.match(line)
        if atx_m:
            level = len(atx_m.group(1))
            _record_section(atx_m.group(2), level, lineno)
            i += 1
            continue

        # Setext heading (`===` or `---` under text)
        if stripped and i + 1 < total_lines and not stripped.startswith(("-", "*", ">", "#")):
            nxt = lines[i + 1].strip()
            if re.fullmatch(r"=+", nxt):
                _record_section(stripped, 1, lineno)
                i += 2
                continue
            if re.fullmatch(r"-{3,}", nxt):
                _record_section(stripped, 2, lineno)
                i += 2
                continue

        if stripped:
            _flush_myst_pending()

        sec_p = _current_sec_path()
        _attach_to_current(
            stack_view,
            doc_assets,
            doc_refs,
            _extract_inline_downloads(line, docname, sec_p, lineno, is_myst=True),
            _extract_inline_refs(line, docname, sec_p, lineno, is_myst=True),
        )
        i += 1

    _flush_myst_pending()
    sections = _finalize_sections(flat_sections, total_lines)
    doc_title = sections[0].title if sections else docname.split("/")[-1].replace("-", " ").title()
    return DocNode(
        docname=docname,
        source_path=path,
        title=doc_title,
        suffix=path.suffix,
        toctree_entries=tuple(toctree_entries),
        sections=sections,
        labels=tuple(dict.fromkeys(doc_labels)),
        assets=tuple(doc_assets),
        outgoing_refs=tuple(doc_refs),
    )


def _iter_section_nodes(sections: tuple[SectionNode, ...]) -> list[SectionNode]:
    out: list[SectionNode] = []
    for sec in sections:
        out.append(sec)
        out.extend(_iter_section_nodes(sec.children))
    return out


def scan_kb(srcdir: Path, *, root_doc_override: str | None = None) -> KBIndex:
    """Scan a Sphinx source directory and return a complete structural :class:`KBIndex`."""
    resolved_src = srcdir.resolve()
    conf_meta = parse_conf_py_metadata(resolved_src / "conf.py")
    root_doc = root_doc_override or str(conf_meta.get("root_doc") or "index")
    suffixes = tuple(dict.fromkeys(conf_meta.get("source_suffix") or [".rst"]))
    extra_excludes = tuple(conf_meta.get("exclude_patterns") or [])
    exclude_patterns = _DEFAULT_EXCLUDES + extra_excludes

    doc_files: dict[str, Path] = {}
    for path in sorted(resolved_src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(resolved_src).as_posix()
        if any(part.startswith(".") for part in path.relative_to(resolved_src).parts):
            continue
        if _is_excluded(rel, exclude_patterns):
            continue
        matched_suffix = next((suf for suf in suffixes if rel.endswith(suf)), None)
        if matched_suffix is None:
            continue
        docname = rel[: -len(matched_suffix)]
        # Prefer earlier suffix in source_suffix order if duplicate stems exist.
        if docname not in doc_files:
            doc_files[docname] = path

    known_docnames = set(doc_files.keys())
    docs: dict[str, DocNode] = {}
    for docname in sorted(doc_files):
        fpath = doc_files[docname]
        if fpath.suffix.lower() in {".md", ".markdown"}:
            docs[docname] = _parse_myst_file(fpath, docname, known_docnames)
        else:
            docs[docname] = _parse_rst_file(fpath, docname, known_docnames)

    label_map: dict[str, tuple[str, str, str]] = {}
    slug_map: dict[str, list[tuple[str, str, str]]] = {}
    toctree_parents: dict[str, list[str]] = {d: [] for d in docs}

    for docname, doc in docs.items():
        for child in doc.toctree_entries:
            if child in toctree_parents and docname not in toctree_parents[child]:
                toctree_parents[child].append(docname)

        all_secs = _iter_section_nodes(doc.sections)
        if not all_secs:
            for lbl in doc.labels:
                label_map.setdefault(lbl, (docname, "", doc.title))
            continue

        # Map doc-level labels (not matched to any section) to first section.
        sec_label_set = {lbl for sec in all_secs for lbl in sec.labels}
        for lbl in doc.labels:
            if lbl not in sec_label_set:
                label_map.setdefault(lbl, (docname, all_secs[0].id, all_secs[0].title))

        for sec in all_secs:
            entry = (docname, sec.id, sec.title)
            for lbl in sec.labels:
                label_map.setdefault(lbl, entry)
            if sec.slug:
                slug_map.setdefault(sec.slug, []).append(entry)
            if sec.id and sec.id != sec.slug:
                slug_map.setdefault(sec.id, []).append(entry)

    # Compute deterministic DFS reading order starting from root_doc.
    root_order_list: list[str] = []
    visited: set[str] = set()

    def _dfs(cur: str) -> None:
        if cur in visited or cur not in docs:
            return
        visited.add(cur)
        root_order_list.append(cur)
        for child in docs[cur].toctree_entries:
            _dfs(child)

    _dfs(root_doc)
    for docname in sorted(docs):
        if docname not in visited:
            root_order_list.append(docname)

    return KBIndex(
        srcdir=resolved_src,
        root_doc=root_doc,
        source_suffixes=suffixes,
        exclude_patterns=exclude_patterns,
        docs=docs,
        label_map=label_map,
        slug_map=slug_map,
        toctree_parents=toctree_parents,
        root_order=tuple(root_order_list),
        conf_meta=conf_meta,
    )
