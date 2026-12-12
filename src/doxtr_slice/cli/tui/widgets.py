"""Textual widgets for KB tree navigation, live outline, and inspector audit."""

from __future__ import annotations

from dataclasses import dataclass

from textual.widgets import Static, Tree
from textual.widgets.tree import TreeNode

from doxtr_slice.cli.tui.state import CheckState, TuiSliceState
from doxtr_slice.models import SectionNode, SliceAudit


@dataclass(frozen=True)
class TreeNodeRef:
    """Payload stored on each node in :class:`KBTreeWidget`."""

    docname: str
    section_path: str = ""
    title: str = ""


class KBTreeWidget(Tree[TreeNodeRef]):
    """Expandable KB tree with tri-state check badges and ``[+intro]`` markers."""

    def __init__(self, state: TuiSliceState, *, id: str = "kb-tree") -> None:
        root_doc = state.index.docs.get(state.index.root_doc)
        root_title = root_doc.title if root_doc else state.index.root_doc
        super().__init__(
            f"{root_title} ({state.index.root_doc})",
            data=TreeNodeRef(docname=state.index.root_doc, title=root_title),
            id=id,
        )
        self.slice_state = state

    def rebuild_tree(self, audit: SliceAudit | None = None) -> None:
        """Populate/refresh tree nodes from ``self.slice_state``."""
        auto_set = set(audit.auto_included_docs) if audit else set()
        query = self.slice_state.search_query.strip().lower()
        self.clear()

        root_doc = self.slice_state.index.docs.get(self.slice_state.index.root_doc)
        seen: set[str] = {self.slice_state.index.root_doc}

        def _sec_matches(sec: SectionNode) -> bool:
            if not query:
                return True
            if query in sec.title.lower() or query in sec.path.lower():
                return True
            return any(_sec_matches(ch) for ch in sec.children)

        def _doc_matches(docname: str) -> bool:
            if not query:
                return True
            doc = self.slice_state.index.docs.get(docname)
            if doc is None:
                return False
            if query in docname.lower() or query in doc.title.lower():
                return True
            if any(_sec_matches(s) for s in doc.sections):
                return True
            return any(_doc_matches(ch) for ch in doc.toctree_entries)

        def _badge(docname: str, section_path: str) -> str:
            st = self.slice_state.node_check_state(docname, section_path)
            if st == CheckState.CHECKED:
                return "[green][x][/green]"
            if st == CheckState.PARTIAL:
                return "[yellow][-][/yellow]"
            if not section_path and docname in auto_set:
                return "[cyan][auto][/cyan]"
            return "[dim][ ][/dim]"

        def _add_sections(
            parent_node: TreeNode[TreeNodeRef],
            docname: str,
            sections: tuple[SectionNode, ...],
        ) -> None:
            for sec in sections:
                if not _sec_matches(sec):
                    continue
                badge = _badge(docname, sec.path)
                lbl = f"{badge} #{sec.slug} — {sec.title}"
                node = parent_node.add(
                    lbl,
                    data=TreeNodeRef(docname=docname, section_path=sec.path, title=sec.title),
                    expand=bool(query),
                )
                _add_sections(node, docname, sec.children)

        def _add_doc(parent_node: TreeNode[TreeNodeRef], docname: str) -> None:
            if not _doc_matches(docname):
                return
            doc = self.slice_state.index.docs.get(docname)
            if doc is None:
                return
            badge = _badge(docname, "")
            intro_tag = "[+intro]" if self.slice_state.effective_intro(docname) else "[-intro]"
            lbl = f"{badge} [bold]{docname}[/bold] — {doc.title} [dim]{intro_tag}[/dim]"
            has_children = bool(doc.sections) or any(
                c in self.slice_state.index.docs for c in doc.toctree_entries
            )
            doc_tree_node = parent_node.add(
                lbl,
                data=TreeNodeRef(docname=docname, section_path="", title=doc.title),
                allow_expand=has_children,
                expand=bool(query),
            )
            _add_sections(doc_tree_node, docname, doc.sections)
            for child_doc in doc.toctree_entries:
                if child_doc not in seen:
                    seen.add(child_doc)
                    _add_doc(doc_tree_node, child_doc)

        if root_doc is not None:
            for child_doc in root_doc.toctree_entries:
                if child_doc not in seen:
                    seen.add(child_doc)
                    _add_doc(self.root, child_doc)

        for docname in sorted(self.slice_state.index.docs):
            if docname not in seen:
                seen.add(docname)
                _add_doc(self.root, docname)

        self.root.expand()

    def refresh_labels(self, audit: SliceAudit | None = None) -> None:
        """Update checkbox badges in-place without collapsing expanded branches."""
        auto_set = set(audit.auto_included_docs) if audit else set()

        def _walk(node: TreeNode[TreeNodeRef]) -> None:
            ref = node.data
            if ref is not None and ref.docname != self.slice_state.index.root_doc:
                st = self.slice_state.node_check_state(ref.docname, ref.section_path)
                if st == CheckState.CHECKED:
                    badge = "[green][x][/green]"
                elif st == CheckState.PARTIAL:
                    badge = "[yellow][-][/yellow]"
                elif not ref.section_path and ref.docname in auto_set:
                    badge = "[cyan][auto][/cyan]"
                else:
                    badge = "[dim][ ][/dim]"

                if not ref.section_path:
                    intro_tag = (
                        "[+intro]" if self.slice_state.effective_intro(ref.docname) else "[-intro]"
                    )
                    node.set_label(
                        f"{badge} [bold]{ref.docname}[/bold] — {ref.title} [dim]{intro_tag}[/dim]"
                    )
                else:
                    slug = ref.section_path.split("/")[-1]
                    node.set_label(f"{badge} #{slug} — {ref.title}")
            for child in node.children:
                _walk(child)

        _walk(self.root)


class OutlinePane(Static):
    """Top-right live outline preview pane."""

    def render_outline(self, state: TuiSliceState, audit: SliceAudit | None) -> None:
        """Render the resulting document outline and structure summary."""
        mode = state.metadata.structure.value
        dirty_tag = " [yellow]*unsaved*[/yellow]" if state.dirty else ""
        lines: list[str] = [
            (
                f"[bold]Resulting Outline[/bold] (mode: [cyan]{mode}[/cyan], "
                f"policy: [cyan]{state.links.unresolved.value}[/cyan]){dirty_tag}"
            ),
            f"[dim]Title:[/dim] {state.metadata.title or state.metadata.name}",
            "",
        ]
        if not state.outline:
            lines.append(
                "[dim]No documents selected. Press Space in the tree to select items.[/dim]"
            )
        else:
            group_titles = {g.id: g.title for g in state.groups}
            for idx, item in enumerate(state.outline):
                marker = ">" if idx == state.selected_outline_idx else " "
                sel = state.selections.get(item.docname)
                sec_count = len(sel.section_paths or ()) if sel else 0
                sec_info = "full doc" if sel and sel.full_doc else f"{sec_count} section(s)"
                grp_tag = (
                    f" [magenta][group:{group_titles.get(item.group_id, item.group_id)}][/magenta]"
                    if item.group_id and mode == "custom"
                    else ""
                )
                lines.append(
                    f"{marker} {idx + 1}. [green]{item.docname}[/green] ({sec_info}){grp_tag}"
                )

        if audit and audit.auto_included_docs:
            lines.append("")
            lines.append(f"[cyan]Auto-included:[/cyan] {', '.join(audit.auto_included_docs)}")
        self.update("\n".join(lines))


class InspectorPane(Static):
    """Bottom-right asset and unresolved-link audit pane."""

    def render_inspector(self, state: TuiSliceState, audit: SliceAudit | None) -> None:
        """Render highlighted node details, assets, and unresolved refs."""
        lines: list[str] = ["[bold]Inspector & Dependency Audit[/bold]"]
        doc = state.index.docs.get(state.focused_doc)
        if doc is not None:
            lines.append(
                f"[dim]Focused:[/dim] {doc.docname}"
                + (f"#{state.focused_section}" if state.focused_section else "")
            )
            lines.append(
                f"[dim]Doc Assets:[/dim] {len(doc.assets)} | "
                f"[dim]Outgoing Refs:[/dim] {len(doc.outgoing_refs)}"
            )
        if audit is None:
            lines.append("")
            lines.append("[dim]Select items to run live asset and cross-reference audit.[/dim]")
        else:
            lines.append("")
            lines.append(
                f"[bold]Slice Totals:[/bold] {len(audit.kept_docs)} doc(s), "
                f"{len(audit.assets)} asset(s), "
                f"{len(audit.unresolved_refs)} unresolved ref(s)"
            )
            if audit.unresolved_refs:
                lines.append(
                    "[yellow]Unresolved refs (press 'a' to include first target):[/yellow]"
                )
                for rec in audit.unresolved_refs[:6]:
                    lines.append(
                        f"  • {rec.source_doc}:{rec.source_line or '?'} -> "
                        f"{rec.reftype}:{rec.reftarget} ({rec.target_doc or '?'})"
                    )
                if len(audit.unresolved_refs) > 6:
                    lines.append(f"  … +{len(audit.unresolved_refs) - 6} more")
        self.update("\n".join(lines))
