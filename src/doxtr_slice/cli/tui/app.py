"""Interactive 3-pane Textual TUI application for ``doxtr-slice``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Input, Static, Tree

from doxtr_slice.cli.project import run_direct_sphinx_build
from doxtr_slice.cli.tui.modals import (
    BuildExportModal,
    GroupModal,
    MetadataModal,
    SaveModal,
)
from doxtr_slice.cli.tui.state import TuiSliceState
from doxtr_slice.cli.tui.widgets import (
    InspectorPane,
    KBTreeWidget,
    OutlinePane,
    TreeNodeRef,
)
from doxtr_slice.exceptions import SliceError
from doxtr_slice.exporter import export_standalone_project
from doxtr_slice.models import SliceAudit, StructureMode


class SliceTuiApp(App[None]):
    """Interactive terminal UI for curating Sphinx/Doxtr documentation slices."""

    TITLE = "doxtr-slice — Knowledge Base Slicer"

    CSS = """
    #search-bar {
        height: auto;
        padding: 0 1;
        margin-top: 1;
    }
    #status-line {
        height: 1;
        padding: 0 1;
        color: $text-muted;
    }
    #main-grid {
        height: 1fr;
        padding: 0 1;
    }
    #kb-tree {
        width: 3fr;
        height: 1fr;
        border: round $primary;
    }
    #right-col {
        width: 2fr;
        height: 1fr;
        margin-left: 1;
    }
    #outline-pane {
        height: 1fr;
        border: round $secondary;
        padding: 0 1;
        overflow-y: auto;
    }
    #inspector-pane {
        height: 1fr;
        border: round $accent;
        padding: 0 1;
        margin-top: 1;
        overflow-y: auto;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("space", "toggle_selected", "Select", priority=True),
        Binding("i", "toggle_intro", "Intro"),
        Binding("slash", "focus_search", "Search"),
        Binding("m", "toggle_structure", "Mode"),
        Binding("J", "move_down", "Move Down"),
        Binding("K", "move_up", "Move Up"),
        Binding("g", "assign_group", "Group"),
        Binding("d", "remove_outline", "Drop"),
        Binding("a", "auto_add_ref", "Add Ref"),
        Binding("M", "edit_metadata", "Metadata"),
        Binding("s", "save_profile", "Save"),
        Binding("ctrl+s", "save_profile", "Save", show=False),
        Binding("b", "run_build_export", "Build/Export"),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]

    def __init__(self, state: TuiSliceState) -> None:
        super().__init__()
        self.slice_state = state
        self._current_audit: SliceAudit | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="Filter KB tree (press / to focus)...", id="search-bar")
        yield Static("", id="status-line")
        with Horizontal(id="main-grid"):
            yield KBTreeWidget(self.slice_state, id="kb-tree")
            with Vertical(id="right-col"):
                yield OutlinePane(id="outline-pane")
                yield InspectorPane(id="inspector-pane")
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_all(rebuild_tree=True)
        self.query_one("#kb-tree", KBTreeWidget).focus()

    def _set_status(self, message: str) -> None:
        self.query_one("#status-line", Static).update(message)

    def _refresh_all(self, *, rebuild_tree: bool = False) -> None:
        try:
            audit = self.slice_state.compute_audit()
        except SliceError as exc:
            audit = None
            self._set_status(f"[red]{exc}[/red]")
        else:
            count = len(audit.kept_docs) if audit else 0
            unresolved = len(audit.unresolved_refs) if audit else 0
            self._set_status(
                f"Profile: {self.slice_state.save_path.name} | "
                f"Selected: {count} doc(s) | Unresolved refs: {unresolved}"
            )
        self._current_audit = audit

        tree = self.query_one("#kb-tree", KBTreeWidget)
        if rebuild_tree:
            tree.rebuild_tree(audit)
        else:
            tree.refresh_labels(audit)

        self.query_one("#outline-pane", OutlinePane).render_outline(self.slice_state, audit)
        self.query_one("#inspector-pane", InspectorPane).render_inspector(self.slice_state, audit)

    def _current_tree_ref(self) -> TreeNodeRef | None:
        tree = self.query_one("#kb-tree", KBTreeWidget)
        if tree.cursor_node is None:
            return None
        return tree.cursor_node.data

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted[TreeNodeRef]) -> None:
        ref = event.node.data
        if ref is not None:
            self.slice_state.focused_doc = ref.docname
            self.slice_state.focused_section = ref.section_path
            self.query_one("#inspector-pane", InspectorPane).render_inspector(
                self.slice_state, self._current_audit
            )

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search-bar":
            self.slice_state.search_query = event.value
            self._refresh_all(rebuild_tree=True)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search-bar":
            self.query_one("#kb-tree", KBTreeWidget).focus()

    def action_focus_search(self) -> None:
        self.query_one("#search-bar", Input).focus()

    def action_cursor_down(self) -> None:
        tree = self.query_one("#kb-tree", KBTreeWidget)
        if tree.has_focus:
            tree.action_cursor_down()

    def action_cursor_up(self) -> None:
        tree = self.query_one("#kb-tree", KBTreeWidget)
        if tree.has_focus:
            tree.action_cursor_up()

    def action_toggle_selected(self) -> None:
        ref = self._current_tree_ref()
        if ref is None:
            return
        self.slice_state.toggle_node(ref.docname, ref.section_path)
        self._refresh_all()

    def action_toggle_intro(self) -> None:
        ref = self._current_tree_ref()
        if ref is None or ref.docname == self.slice_state.index.root_doc:
            return
        new_val = self.slice_state.toggle_intro(ref.docname)
        self._refresh_all()
        self._set_status(f"Updated intro inclusion for {ref.docname}: {'on' if new_val else 'off'}")

    def action_toggle_structure(self) -> None:
        cur = self.slice_state.metadata.structure
        nxt = StructureMode.CUSTOM if cur == StructureMode.PRESERVE else StructureMode.PRESERVE
        self.slice_state.set_structure(nxt)
        self._refresh_all()

    def action_move_down(self) -> None:
        if self.slice_state.metadata.structure != StructureMode.CUSTOM:
            self._set_status("Switch to custom mode (press 'm') to reorder outline items.")
            return
        self.slice_state.move_outline_item(self.slice_state.selected_outline_idx, 1)
        self._refresh_all()

    def action_move_up(self) -> None:
        if self.slice_state.metadata.structure != StructureMode.CUSTOM:
            self._set_status("Switch to custom mode (press 'm') to reorder outline items.")
            return
        self.slice_state.move_outline_item(self.slice_state.selected_outline_idx, -1)
        self._refresh_all()

    def action_remove_outline(self) -> None:
        if self.slice_state.outline:
            self.slice_state.remove_outline_item(self.slice_state.selected_outline_idx)
            self._refresh_all()

    def action_auto_add_ref(self) -> None:
        if not self._current_audit or not self._current_audit.unresolved_refs:
            self._set_status("No unresolved outgoing references to add.")
            return
        rec = self._current_audit.unresolved_refs[0]
        if self.slice_state.add_unresolved_target(rec):
            self._refresh_all()
            self._set_status(f"Added referenced document: {rec.target_doc}")
        else:
            self._set_status(f"Could not add target document: {rec.target_doc or rec.reftarget}")

    def action_assign_group(self) -> None:
        if not self.slice_state.outline:
            self._set_status("Select at least one document first.")
            return
        idx = self.slice_state.selected_outline_idx

        def _done(changed: bool | None) -> None:
            if changed:
                self._refresh_all()

        self.push_screen(GroupModal(self.slice_state, idx), _done)

    def action_edit_metadata(self) -> None:
        def _done(changed: bool | None) -> None:
            if changed:
                self._refresh_all()

        self.push_screen(MetadataModal(self.slice_state), _done)

    def action_save_profile(self) -> None:
        if not self.slice_state.has_selection():
            self._set_status("[red]Select at least one document or section before saving.[/red]")
            return

        def _done(saved: Path | None) -> None:
            if saved is not None:
                self._refresh_all()
                self._set_status(f"[green]Saved slice configuration to {saved}[/green]")

        self.push_screen(SaveModal(self.slice_state), _done)

    def action_run_build_export(self) -> None:
        if not self.slice_state.has_selection():
            self._set_status("[red]Select at least one document or section first.[/red]")
            return

        def _done(choice: tuple[str, str, str] | None) -> None:
            if choice is not None:
                action, dest, _ = choice
                self._execute_build_or_export(action, dest)

        self.push_screen(BuildExportModal(self.slice_state), _done)

    @work(thread=True)
    def _execute_build_or_export(self, action: str, dest: str) -> None:
        try:
            saved = self.slice_state.save()
            cfg = self.slice_state.to_slice_config()
            if action == "export":
                out_path = Path(dest)
                res = export_standalone_project(
                    cfg,
                    self.slice_state.project_root,
                    self.slice_state.index.srcdir,
                    out_path,
                    overwrite=True,
                )
                self.call_from_thread(
                    self._finish_worker,
                    f"[green]Exported standalone project to {res.out_dir}[/green]",
                )
                return

            build_root = run_direct_sphinx_build(
                project_root=self.slice_state.project_root,
                source_dir=self.slice_state.index.srcdir,
                slice_cfg_path=saved,
                slice_cfg=cfg,
                formats=[action],
                builders=[],
                output_dir=None,
                clean=False,
            )
            self.call_from_thread(
                self._finish_worker,
                f"[green]Build ({action}) finished in {build_root}[/green]",
            )
        except Exception as exc:
            self.call_from_thread(self._finish_worker, f"[red]Error: {exc}[/red]")

    def _finish_worker(self, message: str) -> None:
        self._refresh_all()
        self._set_status(message)

    def get_debug_state(self) -> dict[str, Any]:
        """Expose summary dictionary for tests."""
        return {
            "outline": [item.docname for item in self.slice_state.outline],
            "structure": self.slice_state.metadata.structure.value,
            "dirty": self.slice_state.dirty,
        }
