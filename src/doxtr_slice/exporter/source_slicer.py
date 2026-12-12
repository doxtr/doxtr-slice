"""Line-accurate RST and MyST Markdown section slicer for Mode 2 standalone export."""

from __future__ import annotations

import posixpath
import re

from doxtr_slice.models import DocNode, DocSliceSpec, SectionNode
from doxtr_slice.scanner import _EXPLICIT_TEXT_TARGET_RE

_RST_FOOTNOTE_DEF_RE = re.compile(r"^\.\.\s+\[([^\]]+)\](?:\s+(.*))?$")
_RST_EXT_TARGET_RE = re.compile(r"^\.\.\s+_([^:\s][^:]*):\s+(\S.*)$")
_RST_ANON_TARGET_RE = re.compile(r"^\.\.\s+__:\s+(\S.*)$")
_RST_FOOTNOTE_REF_RE = re.compile(r"\[([0-9]+|#[A-Za-z0-9_.-]*|\*|[A-Za-z][A-Za-z0-9_.-]*)\]_")
_RST_INLINE_LINK_REF_RE = re.compile(r"`([^`<>]+)`_|(?<!\w)([A-Za-z][A-Za-z0-9_-]*)_")

_MYST_FOOTNOTE_DEF_RE = re.compile(r"^\[\^([^\]]+)\]:\s*(.*)$")
_MYST_REF_LINK_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s*(\S.*)$")
_MYST_FOOTNOTE_REF_RE = re.compile(r"\[\^([^\]]+)\]")
_MYST_REF_LINK_USE_RE = re.compile(r"\[([^\]]+)\]\[([^\]]*)\]")

_DIRECTIVE_START_RE = re.compile(r"^(\s*)\.\.\s+toctree::\s*$")
_MYST_FENCE_TOCTREE_RE = re.compile(r"^(\s*)(`{3,}|:{3,})\{toctree\}.*$")
_MYST_FENCE_CLOSE_RE = re.compile(r"^(\s*)(`{3,}|:{3,})\s*$")


def _match_keep_relation(path: str, keep_paths: tuple[str, ...]) -> str:
    for kp in keep_paths:
        if path == kp or path.startswith(f"{kp}/"):
            return "selected"
    for kp in keep_paths:
        if kp.startswith(f"{path}/"):
            return "ancestor"
    return "none"


def _is_excluded(path: str, exclude_paths: tuple[str, ...]) -> bool:
    return any(path == ex or path.startswith(f"{ex}/") for ex in exclude_paths)


def _find_rst_heading_end(lines: list[str], start_idx: int, limit_idx: int) -> int:
    """Return 0-based index immediately after the heading lines starting at *start_idx*."""
    i = start_idx
    while i < limit_idx:
        stripped = lines[i].strip()
        if not stripped or stripped.startswith(".. _") or stripped.startswith(".. index::"):
            i += 1
            continue
        # Overline + title + underline
        if (
            i + 2 < limit_idx
            and len(set(lines[i].rstrip())) == 1
            and len(set(lines[i + 2].rstrip())) == 1
            and lines[i].rstrip()[0] == lines[i + 2].rstrip()[0]
        ):
            return i + 3
        # Title + underline
        if i + 1 < limit_idx and lines[i + 1].rstrip() and len(set(lines[i + 1].rstrip())) == 1:
            return i + 2
        return i + 1
    return limit_idx


def _find_myst_heading_end(lines: list[str], start_idx: int, limit_idx: int) -> int:
    i = start_idx
    while i < limit_idx:
        stripped = lines[i].strip()
        if not stripped or re.match(r"^\([A-Za-z0-9_.:-]+\)=\s*$", stripped):
            i += 1
            continue
        if stripped.startswith("#"):
            return i + 1
        if i + 1 < limit_idx and re.fullmatch(r"(=+|-+)\s*", lines[i + 1].strip()):
            return i + 2
        return i + 1
    return limit_idx


def _replace_rst_heading_title(block_lines: list[str], new_title: str) -> list[str]:
    out = list(block_lines)
    for idx, line in enumerate(out):
        stripped = line.strip()
        if not stripped or stripped.startswith(".. _") or stripped.startswith(".. index::"):
            continue
        if (
            idx + 2 < len(out)
            and out[idx].rstrip()
            and len(set(out[idx].rstrip())) == 1
            and out[idx + 2].rstrip()
            and len(set(out[idx + 2].rstrip())) == 1
        ):
            ch = out[idx].rstrip()[0]
            rule = ch * max(len(new_title), len(out[idx].rstrip()))
            out[idx] = rule
            out[idx + 1] = new_title
            out[idx + 2] = rule
            return out
        if idx + 1 < len(out) and out[idx + 1].rstrip() and len(set(out[idx + 1].rstrip())) == 1:
            ch = out[idx + 1].rstrip()[0]
            out[idx] = new_title
            out[idx + 1] = ch * max(len(new_title), len(out[idx + 1].rstrip()))
            return out
        break
    return out


def _replace_myst_heading_title(block_lines: list[str], new_title: str) -> list[str]:
    out = list(block_lines)
    for idx, line in enumerate(out):
        stripped = line.strip()
        if not stripped or re.match(r"^\([A-Za-z0-9_.:-]+\)=\s*$", stripped):
            continue
        m = re.match(r"^(#+)\s+.*$", line)
        if m:
            out[idx] = f"{m.group(1)} {new_title}"
            return out
        if idx + 1 < len(out) and re.fullmatch(r"(=+|-+)\s*", out[idx + 1].strip()):
            ch = out[idx + 1].strip()[0]
            out[idx] = new_title
            out[idx + 1] = ch * max(len(new_title), len(out[idx + 1].strip()))
            return out
        break
    return out


def _resolve_entry_docname(raw_entry: str, current_doc: str) -> str:
    text = raw_entry.strip()
    match = _EXPLICIT_TEXT_TARGET_RE.match(text)
    target = match.group(2).strip() if match else text
    if "://" in target or target == "self":
        return target
    if target.startswith("/"):
        norm = target.lstrip("/")
    elif "/" in current_doc:
        norm = posixpath.normpath(posixpath.join(posixpath.dirname(current_doc), target))
    else:
        norm = posixpath.normpath(target)
    for ext in (".rst", ".md"):
        if norm.endswith(ext):
            norm = norm[: -len(ext)]
            break
    return norm


def _filter_rst_toctrees(
    lines: list[str],
    current_doc: str,
    active_docnames: set[str],
) -> list[str]:
    out: list[str] = []
    i = 0
    total = len(lines)
    while i < total:
        m = _DIRECTIVE_START_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue

        base_indent = len(m.group(1))
        block_lines = [lines[i]]
        i += 1
        while i < total:
            cur = lines[i]
            if not cur.strip():
                block_lines.append(cur)
                i += 1
                continue
            cur_indent = len(cur) - len(cur.lstrip())
            if cur_indent <= base_indent:
                break
            block_lines.append(cur)
            i += 1

        option_lines: list[str] = []
        entry_lines: list[str] = []
        in_entries = False
        is_glob = False
        for bl in block_lines[1:]:
            stripped = bl.strip()
            if not stripped:
                in_entries = True
                continue
            if not in_entries and stripped.startswith(":"):
                option_lines.append(bl)
                if stripped == ":glob:":
                    is_glob = True
                continue
            in_entries = True
            if is_glob and any(ch in stripped for ch in ("*", "?", "[")):
                # Expand glob strictly against active_docnames so excluded files are omitted.
                import fnmatch

                pat = _resolve_entry_docname(stripped, current_doc)
                prefix_indent = bl[: len(bl) - len(bl.lstrip())]
                for active_doc in sorted(active_docnames):
                    if active_doc != current_doc and fnmatch.fnmatch(active_doc, pat):
                        entry_lines.append(f"{prefix_indent}/{active_doc}")
                continue

            resolved = _resolve_entry_docname(stripped, current_doc)
            if "://" in resolved or resolved == "self" or resolved in active_docnames:
                entry_lines.append(bl)

        if entry_lines:
            out.append(block_lines[0])
            out.extend(option_lines)
            out.append("")
            out.extend(entry_lines)
            out.append("")
    return out


def _filter_myst_toctrees(
    lines: list[str],
    current_doc: str,
    active_docnames: set[str],
) -> list[str]:
    out: list[str] = []
    i = 0
    total = len(lines)
    while i < total:
        m = _MYST_FENCE_TOCTREE_RE.match(lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue

        fence_char = m.group(2)[0]
        fence_len = len(m.group(2))
        block_lines = [lines[i]]
        i += 1
        while i < total:
            cur = lines[i]
            block_lines.append(cur)
            cm = _MYST_FENCE_CLOSE_RE.match(cur)
            if cm and cm.group(2)[0] == fence_char and len(cm.group(2)) >= fence_len:
                i += 1
                break
            i += 1

        option_lines: list[str] = []
        entry_lines: list[str] = []
        in_entries = False
        in_yaml = False
        for bl in block_lines[1:-1]:
            stripped = bl.strip()
            if stripped == "---":
                option_lines.append(bl)
                in_yaml = not in_yaml
                continue
            if in_yaml or (
                not in_entries
                and (stripped.startswith(":") or re.match(r"^[A-Za-z0-9_-]+:\s*", stripped))
            ):
                option_lines.append(bl)
                continue
            if not stripped:
                in_entries = True
                continue
            in_entries = True
            resolved = _resolve_entry_docname(stripped, current_doc)
            if "://" in resolved or resolved == "self" or resolved in active_docnames:
                entry_lines.append(bl)

        if entry_lines:
            out.append(block_lines[0])
            out.extend(option_lines)
            if option_lines and option_lines[-1].strip() != "---":
                out.append("")
            out.extend(entry_lines)
            out.append(block_lines[-1])
    return out


def _collect_rst_rescue_blocks(
    lines: list[str], pruned_indices: set[int]
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    footnotes: dict[str, list[str]] = {}
    targets: dict[str, list[str]] = {}
    total = len(lines)
    i = 0
    while i < total:
        if i not in pruned_indices:
            i += 1
            continue
        line = lines[i]
        fm = _RST_FOOTNOTE_DEF_RE.match(line)
        if fm:
            key = fm.group(1).strip()
            blk = [line]
            j = i + 1
            while j < total and j in pruned_indices:
                nxt = lines[j]
                if not nxt.strip() or nxt[0].isspace():
                    blk.append(nxt)
                    j += 1
                else:
                    break
            footnotes[key] = blk
            i = j
            continue
        tm = _RST_EXT_TARGET_RE.match(line)
        if tm:
            key = tm.group(1).strip()
            targets[key.casefold()] = [line]
        i += 1
    return footnotes, targets


def _collect_myst_rescue_blocks(
    lines: list[str], pruned_indices: set[int]
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    footnotes: dict[str, list[str]] = {}
    reflinks: dict[str, list[str]] = {}
    total = len(lines)
    i = 0
    while i < total:
        if i not in pruned_indices:
            i += 1
            continue
        line = lines[i]
        fm = _MYST_FOOTNOTE_DEF_RE.match(line)
        if fm:
            key = fm.group(1).strip()
            blk = [line]
            j = i + 1
            while j < total and j in pruned_indices:
                nxt = lines[j]
                if not nxt.strip() or nxt.startswith(("   ", "\t")):
                    blk.append(nxt)
                    j += 1
                else:
                    break
            footnotes[key] = blk
            i = j
            continue
        rm = _MYST_REF_LINK_DEF_RE.match(line)
        if rm:
            reflinks[rm.group(1).strip().casefold()] = [line]
        i += 1
    return footnotes, reflinks


def _slice_sections_lines(
    lines: list[str],
    doc: DocNode,
    spec: DocSliceSpec,
    *,
    is_myst: bool,
) -> tuple[list[str], set[int]]:
    total = len(lines)
    kept_indices: set[int] = set()
    emitted: list[str] = []

    if not doc.sections:
        kept_indices.update(range(total))
        return list(lines), set()

    first_sec_idx = max(0, doc.sections[0].start_line - 1)
    # Keep document preamble (substitutions, comments, roles, YAML frontmatter).
    for idx in range(first_sec_idx):
        kept_indices.add(idx)
        emitted.append(lines[idx])

    has_single_root = len(doc.sections) == 1
    title_applied = False

    def _emit_range(start_0: int, end_0_excl: int, apply_title: bool) -> None:
        nonlocal title_applied
        chunk = lines[start_0:end_0_excl]
        for idx in range(start_0, end_0_excl):
            kept_indices.add(idx)
        if apply_title and spec.title_override and not title_applied:
            chunk = (
                _replace_myst_heading_title(chunk, spec.title_override)
                if is_myst
                else _replace_rst_heading_title(chunk, spec.title_override)
            )
            title_applied = True
        emitted.extend(chunk)

    def _walk(sec: SectionNode, *, is_root: bool) -> None:
        if _is_excluded(sec.path, spec.exclude_section_paths):
            return

        rel = (
            "selected" if spec.full_doc else _match_keep_relation(sec.path, spec.keep_section_paths)
        )
        if is_root and not spec.full_doc and rel == "none":
            rel = "ancestor"
        if rel == "none":
            return

        start_0 = max(0, sec.start_line - 1)
        end_0_excl = min(total, sec.end_line)
        has_excluded_desc = any(ex.startswith(f"{sec.path}/") for ex in spec.exclude_section_paths)

        if rel == "selected" and not has_excluded_desc:
            _emit_range(start_0, end_0_excl, is_root)
            return

        first_child_0 = (
            min(end_0_excl, max(start_0, sec.children[0].start_line - 1))
            if sec.children
            else end_0_excl
        )
        heading_end_0 = (
            _find_myst_heading_end(lines, start_0, first_child_0)
            if is_myst
            else _find_rst_heading_end(lines, start_0, first_child_0)
        )

        keep_intro = spec.include_intro if (is_root or rel == "ancestor") else True

        if not is_root and not spec.preserve_section_nesting and rel == "ancestor":
            for child in sec.children:
                _walk(child, is_root=False)
            return

        # Emit heading
        _emit_range(start_0, heading_end_0, is_root)
        # Emit intro body if configured
        if keep_intro and heading_end_0 < first_child_0:
            _emit_range(heading_end_0, first_child_0, False)
        elif emitted and emitted[-1].strip():
            emitted.append("")

        for child in sec.children:
            _walk(child, is_root=False)

    for top_sec in doc.sections:
        _walk(top_sec, is_root=has_single_root)

    pruned_indices = set(range(total)) - kept_indices
    return emitted, pruned_indices


def slice_document_source(
    text: str,
    doc: DocNode,
    spec: DocSliceSpec,
    active_docnames: set[str],
) -> str:
    """Slice RST or MyST source *text* according to *spec* while preserving validity."""
    lines = text.splitlines()
    is_myst = doc.suffix.lower() in {".md", ".markdown"}

    if spec.is_ancestor_only and not spec.include_intro:
        # Keep only heading + toctree blocks for non-selected ancestor docs.
        first_end = doc.sections[0].start_line - 1 if doc.sections else 0
        heading_end = (
            _find_myst_heading_end(lines, first_end, len(lines))
            if is_myst
            else _find_rst_heading_end(lines, first_end, len(lines))
        )
        kept = list(lines[:heading_end])
        kept.append("")
        if is_myst:
            i = heading_end
            while i < len(lines):
                fm = _MYST_FENCE_TOCTREE_RE.match(lines[i])
                if fm:
                    fchar = fm.group(2)[0]
                    flen = len(fm.group(2))
                    blk = [lines[i]]
                    i += 1
                    while i < len(lines):
                        blk.append(lines[i])
                        cm = _MYST_FENCE_CLOSE_RE.match(lines[i])
                        i += 1
                        if cm and cm.group(2)[0] == fchar and len(cm.group(2)) >= flen:
                            break
                    kept.extend(_filter_myst_toctrees(blk, doc.docname, active_docnames))
                else:
                    i += 1
        else:
            # Keep only toctree directives from body
            i = heading_end
            while i < len(lines):
                m = _DIRECTIVE_START_RE.match(lines[i])
                if m:
                    base_indent = len(m.group(1))
                    blk = [lines[i]]
                    i += 1
                    while i < len(lines) and (
                        not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > base_indent
                    ):
                        blk.append(lines[i])
                        i += 1
                    kept.extend(_filter_rst_toctrees(blk, doc.docname, active_docnames))
                else:
                    i += 1
        return "\n".join(kept).rstrip() + "\n"

    if spec.full_doc and not spec.exclude_section_paths:
        result_lines = list(lines)
        if spec.title_override and doc.sections:
            s0 = max(0, doc.sections[0].start_line - 1)
            e0 = (
                _find_myst_heading_end(result_lines, s0, len(result_lines))
                if is_myst
                else _find_rst_heading_end(result_lines, s0, len(result_lines))
            )
            replaced = (
                _replace_myst_heading_title(result_lines[s0:e0], spec.title_override)
                if is_myst
                else _replace_rst_heading_title(result_lines[s0:e0], spec.title_override)
            )
            result_lines = [*result_lines[:s0], *replaced, *result_lines[e0:]]
        filtered = (
            _filter_myst_toctrees(result_lines, doc.docname, active_docnames)
            if is_myst
            else _filter_rst_toctrees(result_lines, doc.docname, active_docnames)
        )
        return "\n".join(filtered).rstrip() + "\n"

    emitted, pruned_indices = _slice_sections_lines(lines, doc, spec, is_myst=is_myst)
    filtered = (
        _filter_myst_toctrees(emitted, doc.docname, active_docnames)
        if is_myst
        else _filter_rst_toctrees(emitted, doc.docname, active_docnames)
    )
    joined = "\n".join(filtered)

    # Rescue referenced footnotes / external hyperlink targets from pruned lines.
    if pruned_indices:
        if is_myst:
            fn_map, ref_map = _collect_myst_rescue_blocks(lines, pruned_indices)
            rescued: list[str] = []
            for fid in dict.fromkeys(_MYST_FOOTNOTE_REF_RE.findall(joined)):
                if fid in fn_map and f"[^{fid}]:" not in joined:
                    rescued.extend(["", *fn_map[fid]])
            for m in _MYST_REF_LINK_USE_RE.finditer(joined):
                ref_key = (m.group(2) or m.group(1)).strip().casefold()
                if ref_key in ref_map and f"[{ref_key}]:" not in joined.casefold():
                    rescued.extend(["", *ref_map[ref_key]])
            filtered.extend(rescued)
        else:
            fn_map, tgt_map = _collect_rst_rescue_blocks(lines, pruned_indices)
            rescued = []
            for fid in dict.fromkeys(_RST_FOOTNOTE_REF_RE.findall(joined)):
                if fid in fn_map and f".. [{fid}]" not in joined:
                    rescued.extend(["", *fn_map[fid]])
            for m in _RST_INLINE_LINK_REF_RE.finditer(joined):
                name = (m.group(1) or m.group(2) or "").strip().casefold()
                if name and name in tgt_map and f".. _{name}:" not in joined.casefold():
                    rescued.extend(["", *tgt_map[name]])
            filtered.extend(rescued)

    return "\n".join(filtered).rstrip() + "\n"
