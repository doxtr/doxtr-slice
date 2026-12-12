"""Slice plan resolution, section matching, dependency closure, and pre-build audit."""

from __future__ import annotations

import difflib
import fnmatch
import posixpath
from collections import deque

from doxtr_slice.exceptions import SliceResolutionError
from doxtr_slice.models import (
    AssetRef,
    DocNode,
    DocSliceSpec,
    IncludeRule,
    KBIndex,
    RefEdge,
    ResolvedPlan,
    SectionNode,
    SliceAudit,
    SliceConfig,
    StructureMode,
    UnresolvedLinkPolicy,
    UnresolvedRefRecord,
    VirtualGroupDoc,
)
from doxtr_slice.scanner import slugify


def _iter_sections(sections: tuple[SectionNode, ...]) -> list[SectionNode]:
    out: list[SectionNode] = []
    for sec in sections:
        out.append(sec)
        out.extend(_iter_sections(sec.children))
    return out


def _normalize_doc_target(raw: str) -> str:
    cleaned = raw.strip().lstrip("/")
    for ext in (".rst", ".md"):
        if cleaned.endswith(ext):
            cleaned = cleaned[: -len(ext)]
            break
    return posixpath.normpath(cleaned) if cleaned else ""


def _resolve_doc_list(target: str, index: KBIndex) -> list[str]:
    norm = _normalize_doc_target(target)
    if any(ch in norm for ch in ("*", "?", "[")):
        matched = [d for d in index.root_order if d != index.root_doc and fnmatch.fnmatch(d, norm)]
        if not matched:
            raise SliceResolutionError(f"Include/exclude pattern {target!r} matched no documents.")
        return matched
    if norm in index.docs:
        return [norm]
    suggestions = difflib.get_close_matches(norm, list(index.docs.keys()), n=3, cutoff=0.5)
    hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
    raise SliceResolutionError(f"Unknown document target {target!r} (normalized: {norm!r}).{hint}")


def resolve_section_selector(doc: DocNode, selector: str) -> list[SectionNode]:
    """Match *selector* against sections inside *doc*."""
    all_secs = _iter_sections(doc.sections)
    clean = selector.strip()
    clean_path = clean.strip("/")
    clean_slug = slugify(clean)

    # 1. Exact hierarchical path
    by_path = [s for s in all_secs if s.path == clean_path]
    if by_path:
        return by_path

    # 2. Exact explicit label
    by_label = [s for s in all_secs if clean in s.labels]
    if by_label:
        return by_label

    # 3. Exact ID or slug
    by_id = [s for s in all_secs if s.id == clean or s.slug == clean]
    if len(by_id) == 1:
        return by_id
    if len(by_id) > 1:
        paths = ", ".join(s.path for s in by_id)
        raise SliceResolutionError(
            f"Ambiguous section selector {selector!r} in '{doc.docname}'. "
            f"Use a full section path instead: {paths}"
        )

    # 4. Title / normalized slug match
    by_title = [
        s
        for s in all_secs
        if s.title.casefold() == clean.casefold() or (clean_slug and s.slug == clean_slug)
    ]
    if len(by_title) == 1:
        return by_title
    if len(by_title) > 1:
        paths = ", ".join(s.path for s in by_title)
        raise SliceResolutionError(
            f"Ambiguous section selector {selector!r} in '{doc.docname}'. "
            f"Use a full section path instead: {paths}"
        )

    # 5. Path suffix match (e.g. "transport/tcp" under root "intro-networking/transport/tcp")
    by_suffix = [s for s in all_secs if s.path.endswith(f"/{clean_path}")]
    if len(by_suffix) == 1:
        return by_suffix
    if len(by_suffix) > 1:
        paths = ", ".join(s.path for s in by_suffix)
        raise SliceResolutionError(
            f"Ambiguous section suffix {selector!r} in '{doc.docname}'. Candidates: {paths}"
        )

    available = [s.path for s in all_secs[:12]]
    suggestions = difflib.get_close_matches(clean_slug or clean, [s.path for s in all_secs], n=3)
    hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
    raise SliceResolutionError(
        f"Section {selector!r} not found in '{doc.docname}'. "
        f"Available paths: {', '.join(available) or '(none)'}.{hint}"
    )


def _find_section_by_id(doc: DocNode, sec_id: str) -> SectionNode | None:
    for sec in _iter_sections(doc.sections):
        if sec.id == sec_id or sec_id in sec.labels or sec.slug == sec_id:
            return sec
    return None


def _expand_children_dfs(docname: str, index: KBIndex, seen: set[str]) -> list[str]:
    result: list[str] = []
    doc = index.docs.get(docname)
    if doc is None:
        return result
    for child in doc.toctree_entries:
        if child in index.docs and child not in seen:
            seen.add(child)
            result.append(child)
            result.extend(_expand_children_dfs(child, index, seen))
    return result


class _SpecBuilder:
    def __init__(self, config: SliceConfig) -> None:
        self.full_doc = False
        self.keep_paths: list[str] = []
        self.exclude_paths: list[str] = []
        self.include_intro: bool | None = None
        self.preserve_nesting = config.slice.preserve_section_nesting
        self.title_override = ""
        self.is_auto_included = False

    def merge_full(self, *, include_intro: bool | None, title: str, auto: bool = False) -> None:
        self.full_doc = True
        if include_intro is not None:
            self.include_intro = (
                include_intro
                if self.include_intro is None
                else (self.include_intro or include_intro)
            )
        if title and not self.title_override:
            self.title_override = title
        if not auto:
            self.is_auto_included = False

    def merge_sections(
        self,
        paths: list[str],
        exclude_paths: list[str],
        *,
        include_intro: bool | None,
        title: str,
        auto: bool = False,
    ) -> None:
        for p in paths:
            if p not in self.keep_paths:
                self.keep_paths.append(p)
        for ep in exclude_paths:
            if ep not in self.exclude_paths:
                self.exclude_paths.append(ep)
        if include_intro is not None:
            self.include_intro = (
                include_intro
                if self.include_intro is None
                else (self.include_intro or include_intro)
            )
        if title and not self.title_override:
            self.title_override = title
        if not auto:
            self.is_auto_included = False

    def build(
        self, docname: str, default_intro: bool, *, is_ancestor_only: bool = False
    ) -> DocSliceSpec:
        return DocSliceSpec(
            docname=docname,
            full_doc=self.full_doc,
            keep_section_paths=tuple(self.keep_paths),
            exclude_section_paths=tuple(self.exclude_paths),
            include_intro=default_intro if self.include_intro is None else self.include_intro,
            preserve_section_nesting=self.preserve_nesting,
            title_override=self.title_override,
            is_ancestor_only=is_ancestor_only,
            is_auto_included=self.is_auto_included,
        )


def _is_path_selected(path: str, spec: DocSliceSpec) -> bool:
    for ex in spec.exclude_section_paths:
        if path == ex or path.startswith(f"{ex}/"):
            return False
    if spec.full_doc:
        return True
    if not path:
        return spec.include_intro
    for kp in spec.keep_section_paths:
        if path == kp or path.startswith(f"{kp}/"):
            return True
        if kp.startswith(f"{path}/"):
            return spec.include_intro and spec.preserve_section_nesting
    return False


def _resolve_ref_target(
    edge: RefEdge,
    index: KBIndex,
) -> tuple[str, str, str] | None:
    """Resolve an outgoing :class:`RefEdge` to ``(target_doc, section_path, title)``."""
    if edge.reftype == "doc":
        target_doc = _normalize_doc_target(edge.reftarget)
        doc = index.docs.get(target_doc)
        if doc is None:
            return None
        return target_doc, "", doc.title

    if edge.reftype in {"ref", "numref", "term"}:
        lbl_hit = index.label_map.get(edge.reftarget)
        if lbl_hit is not None:
            t_doc, sec_id, title = lbl_hit
            doc = index.docs.get(t_doc)
            sec = _find_section_by_id(doc, sec_id) if doc and sec_id else None
            return t_doc, sec.path if sec else "", title

        slug_hits = index.slug_map.get(slugify(edge.reftarget)) or index.slug_map.get(
            edge.reftarget
        )
        if slug_hits:
            t_doc, sec_id, title = slug_hits[0]
            doc = index.docs.get(t_doc)
            sec = _find_section_by_id(doc, sec_id) if doc and sec_id else None
            return t_doc, sec.path if sec else "", title
    return None


def _is_target_kept(
    target_doc: str, target_sec_path: str, specs: dict[str, DocSliceSpec], index: KBIndex
) -> bool:
    if target_doc == index.root_doc:
        return True
    spec = specs.get(target_doc)
    if spec is None:
        return False
    if spec.full_doc:
        return not any(
            target_sec_path == ex or target_sec_path.startswith(f"{ex}/")
            for ex in spec.exclude_section_paths
        )
    if not target_sec_path:
        # Link to top of partially sliced doc: valid as long as the doc itself is kept.
        return True
    return any(
        (target_sec_path == kp or target_sec_path.startswith(f"{kp}/"))
        and not any(
            target_sec_path == ex or target_sec_path.startswith(f"{ex}/")
            for ex in spec.exclude_section_paths
        )
        for kp in spec.keep_section_paths
    )


def _shortest_ancestors_to_root(docname: str, index: KBIndex) -> list[str]:
    if docname == index.root_doc:
        return []
    queue: deque[tuple[str, list[str]]] = deque([(docname, [])])
    visited: set[str] = {docname}
    while queue:
        cur, path = queue.popleft()
        for parent in index.toctree_parents.get(cur, ()):
            if parent == index.root_doc:
                return list(reversed(path))
            if parent not in visited:
                visited.add(parent)
                queue.append((parent, [*path, parent]))
    return []


def resolve_slice_plan(config: SliceConfig, index: KBIndex) -> ResolvedPlan:
    """Resolve *config* against *index* into a deterministic :class:`ResolvedPlan`."""
    builders: dict[str, _SpecBuilder] = {}
    ordered_explicit_docs: list[str] = []
    warnings: list[str] = []

    def _get_builder(docname: str) -> _SpecBuilder:
        if docname not in builders:
            builders[docname] = _SpecBuilder(config)
            ordered_explicit_docs.append(docname)
        return builders[docname]

    def _apply_include_rule(rule: IncludeRule) -> list[str]:
        rule_docs: list[str] = []
        if rule.target.startswith("ref:"):
            label = rule.target[4:].strip()
            hit = index.label_map.get(label)
            if hit is None:
                raise SliceResolutionError(f"Unknown label target {rule.target!r}.")
            target_doc, sec_id, _ = hit
            doc = index.docs[target_doc]
            sec = _find_section_by_id(doc, sec_id) if sec_id else None
            b = _get_builder(target_doc)
            if sec is None or (
                doc.sections and sec.path == doc.sections[0].path and not rule.sections
            ):
                b.merge_full(include_intro=rule.include_intro, title=rule.title)
            else:
                b.merge_sections([sec.path], [], include_intro=rule.include_intro, title=rule.title)
            rule_docs.append(target_doc)
            return rule_docs

        matched_docs = _resolve_doc_list(rule.target, index)
        for docname in matched_docs:
            doc = index.docs[docname]
            b = _get_builder(docname)
            if rule.sections:
                keep_paths = [
                    s.path for sel in rule.sections for s in resolve_section_selector(doc, sel)
                ]
                excl_paths = [
                    s.path
                    for sel in rule.exclude_sections
                    for s in resolve_section_selector(doc, sel)
                ]
                b.merge_sections(
                    keep_paths,
                    excl_paths,
                    include_intro=rule.include_intro,
                    title=rule.title,
                )
            else:
                excl_paths = [
                    s.path
                    for sel in rule.exclude_sections
                    for s in resolve_section_selector(doc, sel)
                ]
                b.merge_full(include_intro=rule.include_intro, title=rule.title)
                if excl_paths:
                    b.merge_sections([], excl_paths, include_intro=rule.include_intro, title="")
            if docname not in rule_docs:
                rule_docs.append(docname)

            if rule.effective_include_children():
                seen = {docname}
                for child_doc in _expand_children_dfs(docname, index, seen):
                    cb = _get_builder(child_doc)
                    cb.merge_full(include_intro=rule.include_intro, title="")
        return rule_docs

    top_level_docs: list[str] = []
    for rule in config.includes:
        for d in _apply_include_rule(rule):
            if d not in top_level_docs:
                top_level_docs.append(d)

    group_doc_map: dict[str, list[str]] = {}
    for grp in config.groups:
        g_docs: list[str] = []
        for rule in grp.includes:
            for d in _apply_include_rule(rule):
                if d not in g_docs:
                    g_docs.append(d)
        group_doc_map[grp.id] = g_docs

    # Apply explicit [[exclude]] rules and remember whole-excluded docs so auto_include respects them.
    fully_excluded_docs: set[str] = set()
    for ex_rule in config.excludes:
        ex_docs = _resolve_doc_list(ex_rule.target, index)
        for docname in ex_docs:
            if not ex_rule.sections:
                fully_excluded_docs.add(docname)
                builders.pop(docname, None)
            elif docname in builders:
                doc = index.docs[docname]
                ex_paths = [
                    s.path for sel in ex_rule.sections for s in resolve_section_selector(doc, sel)
                ]
                builders[docname].exclude_paths.extend(
                    p for p in ex_paths if p not in builders[docname].exclude_paths
                )

    def _materialize_specs() -> dict[str, DocSliceSpec]:
        return {
            docname: b.build(docname, config.slice.include_intro) for docname, b in builders.items()
        }

    # Optional transitive dependency closure when links.unresolved == "auto_include".
    auto_included: set[str] = set()
    if config.links.unresolved == UnresolvedLinkPolicy.AUTO_INCLUDE:
        max_hops = config.links.auto_include_depth
        hop = 0
        while max_hops == 0 or hop < max_hops:
            hop += 1
            current_specs = _materialize_specs()
            added_any = False
            for docname, spec in list(current_specs.items()):
                doc = index.docs[docname]
                for edge in doc.outgoing_refs:
                    if not _is_path_selected(edge.source_section_path, spec):
                        continue
                    resolved = _resolve_ref_target(edge, index)
                    if resolved is None:
                        continue
                    t_doc, t_sec_path, _ = resolved
                    if t_doc in fully_excluded_docs or t_doc == index.root_doc:
                        continue
                    if _is_target_kept(t_doc, t_sec_path, current_specs, index):
                        continue

                    existed = t_doc in builders
                    tb = _get_builder(t_doc)
                    if not existed:
                        tb.is_auto_included = True
                        auto_included.add(t_doc)
                        has_kept_parent = any(
                            p in builders for p in index.toctree_parents.get(t_doc, ())
                        )
                        if not has_kept_parent and t_doc not in top_level_docs:
                            top_level_docs.append(t_doc)
                    target_node = index.docs[t_doc]
                    is_root_sec = not t_sec_path or (
                        target_node.sections and t_sec_path == target_node.sections[0].path
                    )
                    if is_root_sec:
                        tb.merge_full(include_intro=None, title="", auto=True)
                    else:
                        tb.merge_sections([t_sec_path], [], include_intro=None, title="", auto=True)
                    added_any = True
            if not added_any:
                break

    specs = _materialize_specs()
    ancestor_docs: set[str] = set()
    virtual_groups: list[VirtualGroupDoc] = []
    root_toctree_blocks: list[tuple[str, tuple[str, ...]]] = []

    if config.slice.structure == StructureMode.PRESERVE:
        if config.groups:
            warnings.append("[[group]] entries are ignored when slice.structure = 'preserve'.")
        for docname in list(specs.keys()):
            for anc in _shortest_ancestors_to_root(docname, index):
                if anc not in specs and anc not in fully_excluded_docs:
                    ancestor_docs.add(anc)
                    specs[anc] = DocSliceSpec(
                        docname=anc,
                        full_doc=True,
                        include_intro=config.slice.include_ancestor_body,
                        preserve_section_nesting=config.slice.preserve_section_nesting,
                        is_ancestor_only=True,
                    )
        kept_docs = tuple(d for d in index.root_order if d in specs and d != index.root_doc)
        root_node = index.docs.get(index.root_doc)
        if root_node is not None:
            top_entries = tuple(e for e in root_node.toctree_entries if e in specs)
            orphan_entries = tuple(
                d
                for d in kept_docs
                if d not in top_entries and not _shortest_ancestors_to_root(d, index)
            )
            combined = top_entries + orphan_entries
            if combined:
                root_toctree_blocks.append(("", combined))
    else:
        kept_list: list[str] = []

        def _append_with_kept_children(docname: str) -> None:
            if docname not in specs or docname == index.root_doc or docname in kept_list:
                return
            kept_list.append(docname)
            doc_node = index.docs.get(docname)
            if doc_node is not None:
                for ch in doc_node.toctree_entries:
                    _append_with_kept_children(ch)

        filtered_top = tuple(d for d in top_level_docs if d in specs and d != index.root_doc)
        for d in filtered_top:
            _append_with_kept_children(d)
        if filtered_top:
            root_toctree_blocks.append(("", filtered_top))

        for grp in config.groups:
            children = tuple(
                d for d in group_doc_map.get(grp.id, []) if d in specs and d != index.root_doc
            )
            if not children:
                continue
            for d in children:
                _append_with_kept_children(d)
            if grp.preface.strip():
                vdoc_name = f"_slice_groups/{grp.id}"
                virtual_groups.append(
                    VirtualGroupDoc(
                        docname=vdoc_name,
                        group_id=grp.id,
                        title=grp.title,
                        preface=grp.preface,
                        children_docnames=children,
                    )
                )
                root_toctree_blocks.append(("", (vdoc_name,)))
            else:
                root_toctree_blocks.append((grp.title, children))

        for d in index.root_order:
            if d in specs and d != index.root_doc and d not in kept_list:
                kept_list.append(d)
        kept_docs = tuple(kept_list)

    return ResolvedPlan(
        config=config,
        kept_docs=kept_docs,
        doc_specs=specs,
        ancestor_docs=frozenset(ancestor_docs),
        virtual_groups=tuple(virtual_groups),
        root_toctree_blocks=tuple(root_toctree_blocks),
        auto_included=frozenset(auto_included),
        warnings=tuple(warnings),
    )


def audit_slice_plan(plan: ResolvedPlan, index: KBIndex) -> SliceAudit:
    """Analyze a resolved slice plan for kept docs, assets, and unresolved outgoing refs."""
    partial_docs = tuple(d for d in plan.kept_docs if not plan.doc_specs[d].full_doc)
    auto_docs = tuple(d for d in plan.kept_docs if d in plan.auto_included)

    kept_assets: list[AssetRef] = []
    unresolved_refs: list[UnresolvedRefRecord] = []

    for docname in plan.kept_docs:
        doc = index.docs.get(docname)
        spec = plan.doc_specs.get(docname)
        if doc is None or spec is None:
            continue

        for asset in doc.assets:
            if _is_path_selected(asset.source_section_path, spec):
                kept_assets.append(asset)

        for edge in doc.outgoing_refs:
            if not _is_path_selected(edge.source_section_path, spec):
                continue
            resolved = _resolve_ref_target(edge, index)
            if resolved is None:
                continue
            t_doc, t_sec_path, t_title = resolved
            if _is_target_kept(t_doc, t_sec_path, plan.doc_specs, index):
                continue

            policy = plan.config.links.unresolved
            display = edge.explicit_text or t_title
            if policy == UnresolvedLinkPolicy.EXTERNAL and plan.config.links.base_url:
                base = plan.config.links.base_url.rstrip("/")
                sec_frag = f"#{t_sec_path.split('/')[-1]}" if t_sec_path else ""
                resolved_val = f"{base}/{t_doc}.html{sec_frag}"
            else:
                resolved_val = f"{display}{plan.config.links.plain_suffix}"

            unresolved_refs.append(
                UnresolvedRefRecord(
                    source_doc=docname,
                    source_line=edge.line,
                    reftype=edge.reftype,
                    reftarget=edge.reftarget,
                    target_doc=t_doc,
                    target_title=t_title,
                    action=policy.value,
                    resolved_value=resolved_val,
                )
            )

    return SliceAudit(
        kept_docs=plan.kept_docs,
        partial_docs=partial_docs,
        auto_included_docs=auto_docs,
        assets=tuple(kept_assets),
        unresolved_refs=tuple(unresolved_refs),
        warnings=plan.warnings,
    )
