"""Sphinx doctree pruning transform (runs at priority 800, before SphinxDomains)."""

from __future__ import annotations

from typing import Any

from docutils import nodes
from docutils.frontend import get_default_settings
from docutils.parsers.rst import Parser as RstParser
from docutils.utils import new_document
from sphinx import addnodes
from sphinx.transforms import SphinxTransform

from doxtr_slice.models import DocSliceSpec, StructureMode
from doxtr_slice.scanner import slugify
from doxtr_slice.sphinx_ext.state import SliceBuildState


def _extract_title_text(section: nodes.section) -> str:
    for child in section.children:
        if isinstance(child, nodes.title):
            return str(child.astext()).strip()
    return ""


def _set_title_text(section: nodes.section, new_title: str) -> None:
    for child in section.children:
        if isinstance(child, nodes.title):
            child.clear()
            child += nodes.Text(new_title)
            return
    section.insert(0, nodes.title("", new_title))


def _section_slug(section: nodes.section) -> str:
    title = _extract_title_text(section)
    slug = slugify(title)
    if slug:
        return slug
    ids = section.get("ids", [])
    return str(ids[0]) if ids else ""


def _parse_rst_blocks(text: str, settings: Any) -> list[nodes.Node]:
    """Parse an RST preface snippet into docutils block nodes."""
    stripped = text.strip()
    if not stripped:
        return []
    try:
        parser = RstParser()
        doc_settings = get_default_settings(parser)
        # Preserve basic reporting compatibility without mutating caller settings.
        temp_doc = new_document("<doxtr-slice-preface>", doc_settings)
        parser.parse(stripped, temp_doc)
        return [child.deepcopy() for child in temp_doc.children]
    except Exception:
        return [
            nodes.paragraph("", para.strip()) for para in stripped.split("\n\n") if para.strip()
        ]


def _make_toctree_node(
    docname: str,
    entries: tuple[str, ...],
    *,
    caption: str = "",
) -> nodes.compound:
    subnode = addnodes.toctree()
    subnode["parent"] = docname
    subnode["entries"] = [(None, target) for target in entries]
    subnode["includefiles"] = list(entries)
    subnode["maxdepth"] = 4
    subnode["caption"] = caption or None
    subnode["rawcaption"] = caption or None
    subnode["glob"] = False
    subnode["hidden"] = False
    subnode["includehidden"] = False
    subnode["numbered"] = 0
    subnode["titlesonly"] = False
    subnode["rawentries"] = list(entries)

    wrapper = nodes.compound(classes=["toctree-wrapper"])
    wrapper.append(subnode)
    return wrapper


def _filter_toctree_nodes(root: nodes.Node, active_docnames: set[str]) -> None:
    """Filter existing ``addnodes.toctree`` nodes inside *root* to active docs only."""
    for toc in list(root.findall(addnodes.toctree)):
        new_entries = [
            (title, ref)
            for title, ref in toc.get("entries", [])
            if ref in active_docnames or "://" in str(ref) or ref == "self"
        ]
        new_includefiles = [f for f in toc.get("includefiles", []) if f in active_docnames]
        if not new_entries and not new_includefiles:
            parent = toc.parent
            if (
                isinstance(parent, nodes.compound)
                and "toctree-wrapper" in parent.get("classes", [])
                and len(parent.children) == 1
                and parent.parent is not None
            ):
                parent.parent.remove(parent)
            elif parent is not None:
                parent.remove(toc)
            continue
        toc["entries"] = new_entries
        toc["includefiles"] = new_includefiles


def _snapshot_catalog(document: nodes.document, docname: str, state: SliceBuildState) -> None:
    """Capture all section IDs, slugs, and explicit labels before pruning."""
    for sec in document.findall(nodes.section):
        title = _extract_title_text(sec)
        sec_ids = [str(x) for x in sec.get("ids", [])]
        anchor = sec_ids[0] if sec_ids else slugify(title)
        for sec_id in sec_ids:
            state.record_target(sec_id, docname, sec_id, title)
        for sec_name in sec.get("names", []):
            state.record_target(str(sec_name), docname, anchor, title)
        slug = slugify(title)
        if slug:
            state.record_target(slug, docname, anchor, title)

    # Also capture explicit targets (`.. _label:`) pointing to a section or block.
    for label_name, target_id in document.nameids.items():
        if target_id and target_id in document.ids:
            node = document.ids[target_id]
            title = (
                _extract_title_text(node) if isinstance(node, nodes.section) else str(label_name)
            )
            state.record_target(str(label_name), docname, str(target_id), title)


def _purge_removed_ids_and_fix_refs(
    document: nodes.document,
    docname: str,
    env: Any,
) -> None:
    """Remove purged IDs/names from *document* and rewrite broken internal refs."""
    surviving_ids: set[str] = set()
    for elem in document.findall(nodes.Element):
        for elem_id in elem.get("ids", []):
            surviving_ids.add(str(elem_id))

    removed_ids = {str(k) for k in document.ids if str(k) not in surviving_ids}
    removed_names = {
        str(name)
        for name, target_id in document.nameids.items()
        if target_id is None or str(target_id) not in surviving_ids
    }
    if not removed_ids and not removed_names:
        return

    # Convert intra-doc <reference refid="..."> (InternalTargets @660) AND unresolved
    # <reference refname="..."> (prior to DanglingReferences @850) pointing to pruned
    # targets into pending_xref so missing-reference applies the slice link policy.
    for ref in list(document.findall(nodes.reference)):
        refid = ref.get("refid")
        refname = ref.get("refname")
        matched_target: str | None = None
        if refid and str(refid) in removed_ids:
            matched_target = str(refid)
        elif refname and str(refname) in removed_names:
            matched_target = str(refname)

        if matched_target is not None:
            if refname and hasattr(document, "refnames"):
                ref_list = document.refnames.get(str(refname))
                if isinstance(ref_list, list) and ref in ref_list:
                    ref_list.remove(ref)
                    if not ref_list:
                        document.refnames.pop(str(refname), None)
            xref = addnodes.pending_xref(
                "",
                refdomain="std",
                reftype="ref",
                reftarget=matched_target,
                refdoc=docname,
                refexplicit=True,
                refwarn=False,
                slice_pruned_doc=docname,
            )
            xref += nodes.inline("", ref.astext())
            ref.replace_self(xref)

    # Strip backrefs to pruned footnotes/references on surviving footnotes/citations.
    for note_cls in (nodes.footnote, nodes.citation):
        for note_node in document.findall(note_cls):
            if "backrefs" in note_node:
                note_node["backrefs"] = [
                    bid for bid in note_node["backrefs"] if str(bid) not in removed_ids
                ]

    for dead_id in removed_ids:
        document.ids.pop(dead_id, None)

    for name in removed_names:
        document.nameids.pop(name, None)
        document.nametypes.pop(name, None)

    # Clean up sphinx-needs entries belonging to pruned sections if sphinx-needs is active.
    needs_map = getattr(env, "needs_all_needs", None)
    if isinstance(needs_map, dict):
        for need_id in list(needs_map.keys()):
            need = needs_map.get(need_id)
            if not isinstance(need, dict):
                continue
            if need.get("docname") == docname:
                tid = str(need.get("target_id") or need.get("id") or "")
                if tid and tid not in surviving_ids:
                    needs_map.pop(need_id, None)


def _rescue_footnotes_and_citations(
    document: nodes.document,
    all_notes: dict[str, nodes.Element],
) -> None:
    """Attach footnotes/citations referenced by surviving nodes if their source was pruned."""
    if not all_notes:
        return

    present_ids = {
        str(eid) for elem in document.findall(nodes.Element) for eid in elem.get("ids", [])
    }

    referenced_ids: list[str] = []
    for ref_cls in (nodes.footnote_reference, nodes.citation_reference):
        for ref in document.findall(ref_cls):
            refid = ref.get("refid")
            if refid and str(refid) not in present_ids and str(refid) not in referenced_ids:
                referenced_ids.append(str(refid))

    if not referenced_ids:
        return

    container: nodes.Element = next(
        (c for c in document.children if isinstance(c, nodes.section)),
        document,
    )
    for rid in referenced_ids:
        note = all_notes.get(rid)
        if note is not None:
            container.append(note)
            for nid in note.get("ids", []):
                present_ids.add(str(nid))


def _is_excluded(path: str, exclude_paths: tuple[str, ...]) -> bool:
    return any(path == ex or path.startswith(f"{ex}/") for ex in exclude_paths)


def _match_keep_relation(path: str, keep_paths: tuple[str, ...]) -> str:
    """Return ``'selected'``, ``'ancestor'``, or ``'none'`` for section *path*."""
    for kp in keep_paths:
        if path == kp or path.startswith(f"{kp}/"):
            return "selected"
    for kp in keep_paths:
        if kp.startswith(f"{path}/"):
            return "ancestor"
    return "none"


def _prune_section_children(
    sec: nodes.section,
    parent_path: str,
    spec: DocSliceSpec,
    *,
    is_root_section: bool,
    keep_doc_intro: bool,
) -> tuple[list[nodes.section], int]:
    """Prune *sec* in place; return ``(promoted_sections, pruned_count)``."""
    slug = _section_slug(sec)
    cur_path = f"{parent_path}/{slug}" if parent_path else slug
    pruned_count = 0

    if _is_excluded(cur_path, spec.exclude_section_paths):
        return [], 1

    relation = (
        "selected" if spec.full_doc else _match_keep_relation(cur_path, spec.keep_section_paths)
    )

    # First-level root section always serves as the document page container when partial.
    if is_root_section and not spec.full_doc and relation == "none":
        relation = "ancestor"

    if relation == "none":
        return [], 1

    if relation == "selected" and not any(
        ex.startswith(f"{cur_path}/") for ex in spec.exclude_section_paths
    ):
        # Entire subtree kept intact!
        return [sec], 0

    # Otherwise, walk children: filter non-section blocks and recurse into child sections.
    keep_intro_here = (
        keep_doc_intro
        if is_root_section
        else (spec.include_intro if relation == "ancestor" else True)
    )

    new_children: list[nodes.Node] = []
    promoted_from_here: list[nodes.section] = []
    pending_attached: list[nodes.Node] = []

    children_list = list(sec.children)
    for child in children_list:
        if isinstance(child, nodes.title):
            new_children.append(child)
            continue

        if isinstance(child, (nodes.target, addnodes.index, nodes.comment)):
            pending_attached.append(child)
            continue

        if isinstance(child, nodes.section):
            kept_subs, sub_pruned = _prune_section_children(
                child,
                cur_path,
                spec,
                is_root_section=False,
                keep_doc_intro=keep_doc_intro,
            )
            pruned_count += sub_pruned
            if kept_subs:
                # Attach preceding targets/index nodes belonging to the kept subsection.
                new_children.extend(pending_attached)
                if is_root_section or spec.preserve_section_nesting or relation == "selected":
                    new_children.extend(kept_subs)
                else:
                    promoted_from_here.extend(kept_subs)
            pending_attached.clear()
            continue

        # Non-section body block.
        if keep_intro_here:
            new_children.extend(pending_attached)
            new_children.append(child)
        pending_attached.clear()

    if keep_intro_here and pending_attached:
        new_children.extend(pending_attached)

    if not is_root_section and not spec.preserve_section_nesting and relation == "ancestor":
        return promoted_from_here, pruned_count

    sec.children = new_children
    for ch in sec.children:
        ch.parent = sec
    if not is_root_section and promoted_from_here:
        return [sec, *promoted_from_here], pruned_count
    return [sec], pruned_count


class SlicePruneTransform(SphinxTransform):
    """Prune unselected sections & rewrite root/ancestor toctrees prior to domain indexing."""

    default_priority = 800

    def apply(self, **kwargs: Any) -> None:
        state: SliceBuildState | None = getattr(self.env, "_doxtr_slice_state", None)
        if state is None or state.fallback_only:
            return

        docname = self.env.current_document.docname
        document = self.document
        plan = state.plan

        # Record all sections/labels before modifying the doctree.
        _snapshot_catalog(document, docname, state)

        # 1. Root document handling.
        if docname == state.kb_index.root_doc:
            self._transform_root_doc(document, docname, state)
            _purge_removed_ids_and_fix_refs(document, docname, self.env)
            return

        # 2. Virtual group document: keep intact.
        if docname in state.virtual_groups_by_doc:
            return

        # 3. Regular KB document.
        spec = plan.doc_specs.get(docname)
        if spec is None:
            return

        all_notes: dict[str, nodes.Element] = {}
        for note_cls in (nodes.footnote, nodes.citation):
            for note_node in document.findall(note_cls):
                for nid in note_node.get("ids", []):
                    all_notes[str(nid)] = note_node

        if spec.is_ancestor_only and not state.config.slice.include_ancestor_body:
            self._strip_ancestor_body(document, state.active_docnames)
        elif not spec.full_doc or spec.exclude_section_paths:
            pruned_here = self._prune_partial_doc(document, spec)
            state.pruned_sections_count += pruned_here
            if pruned_here > 0:
                state.pruned_docs_count += 1
            _rescue_footnotes_and_citations(document, all_notes)

        if spec.title_override:
            first_sec = next((c for c in document.children if isinstance(c, nodes.section)), None)
            if isinstance(first_sec, nodes.section):
                _set_title_text(first_sec, spec.title_override)

        _filter_toctree_nodes(document, state.active_docnames)
        _purge_removed_ids_and_fix_refs(document, docname, self.env)

    def _transform_root_doc(
        self,
        document: nodes.document,
        docname: str,
        state: SliceBuildState,
    ) -> None:
        plan = state.plan
        cfg = state.config
        rewrite_root = cfg.slice.structure == StructureMode.CUSTOM or (
            cfg.slice.replace_root_body and bool(cfg.slice.title or cfg.slice.preface)
        )
        if not rewrite_root:
            if cfg.slice.title:
                first_sec = next(
                    (c for c in document.children if isinstance(c, nodes.section)), None
                )
                if isinstance(first_sec, nodes.section):
                    _set_title_text(first_sec, cfg.slice.title)
            _filter_toctree_nodes(document, state.active_docnames)
            return

        existing_title = ""
        first_sec = next((c for c in document.children if isinstance(c, nodes.section)), None)
        if isinstance(first_sec, nodes.section):
            existing_title = _extract_title_text(first_sec)

        title = cfg.slice.title or existing_title or cfg.slice.name
        root_id = slugify(title) or "index"
        new_root = nodes.section(ids=[root_id], names=[root_id])
        new_root += nodes.title("", title)

        if cfg.slice.preface.strip():
            for block in _parse_rst_blocks(cfg.slice.preface, document.settings):
                new_root += block

        for caption, entries in plan.root_toctree_blocks:
            if entries:
                new_root += _make_toctree_node(docname, entries, caption=caption)

        document.children = [new_root]
        new_root.parent = document
        document.ids[root_id] = new_root
        document.nameids[root_id] = root_id
        document.nametypes[root_id] = False

    def _strip_ancestor_body(
        self,
        document: nodes.document,
        active_docnames: set[str],
    ) -> None:
        for sec in list(document.children):
            if not isinstance(sec, nodes.section):
                continue
            kept_nodes: list[nodes.Node] = []
            for child in sec.children:
                if isinstance(child, nodes.title):
                    kept_nodes.append(child)
                elif isinstance(child, addnodes.toctree) or (
                    isinstance(child, nodes.compound)
                    and "toctree-wrapper" in child.get("classes", [])
                ):
                    kept_nodes.append(child)
            sec.children = kept_nodes
            for ch in sec.children:
                ch.parent = sec
        _filter_toctree_nodes(document, active_docnames)

    def _prune_partial_doc(self, document: nodes.document, spec: DocSliceSpec) -> int:
        total_pruned = 0
        top_sections = [c for c in document.children if isinstance(c, nodes.section)]
        has_single_root = len(top_sections) == 1

        new_doc_children: list[nodes.Node] = []
        for child in document.children:
            if not isinstance(child, nodes.section):
                new_doc_children.append(child)
                continue
            kept_secs, pruned_cnt = _prune_section_children(
                child,
                "",
                spec,
                is_root_section=has_single_root,
                keep_doc_intro=spec.include_intro,
            )
            total_pruned += pruned_cnt
            new_doc_children.extend(kept_secs)

        document.children = new_doc_children
        for ch in document.children:
            ch.parent = document
        return total_pruned
