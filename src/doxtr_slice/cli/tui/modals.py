"""Modal screens for metadata editing, grouping, TOML saving, and build/export."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static, TextArea

from doxtr_slice.cli.tui.state import TuiSliceState
from doxtr_slice.models import StructureMode, UnresolvedLinkPolicy


class MetadataModal(ModalScreen[bool]):
    """Modal dialog for editing slice metadata and link-handling policy."""

    CSS = """
    MetadataModal {
        align: center middle;
    }
    #meta-dialog {
        width: 78;
        height: 85%;
        border: tall $primary;
        background: $surface;
        padding: 1 2;
    }
    #meta-scroll {
        height: 1fr;
    }
    .field-label {
        margin-top: 1;
        color: $text-muted;
    }
    .modal-actions {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    """

    def __init__(self, state: TuiSliceState) -> None:
        super().__init__()
        self.slice_state = state

    def compose(self) -> ComposeResult:
        meta = self.slice_state.metadata
        links = self.slice_state.links
        with Vertical(id="meta-dialog"):
            yield Label("[bold]Slice Metadata & Policy[/bold]")
            with VerticalScroll(id="meta-scroll"):
                yield Label("Slice Name (slug)", classes="field-label")
                yield Input(value=meta.name, id="meta-name")
                yield Label("Title", classes="field-label")
                yield Input(value=meta.title, id="meta-title")
                yield Label("Subtitle", classes="field-label")
                yield Input(value=meta.subtitle, id="meta-subtitle")
                yield Label("Author", classes="field-label")
                yield Input(value=meta.author, id="meta-author")
                yield Label("Version", classes="field-label")
                yield Input(value=meta.version, id="meta-version")
                yield Label("Structure Mode", classes="field-label")
                yield Select(
                    [(m.value, m.value) for m in StructureMode],
                    value=meta.structure.value,
                    allow_blank=False,
                    id="meta-structure",
                )
                yield Checkbox(
                    "Include intro paragraphs by default",
                    value=meta.include_intro,
                    id="meta-intro",
                )
                yield Label("Unresolved Link Policy", classes="field-label")
                yield Select(
                    [(p.value, p.value) for p in UnresolvedLinkPolicy],
                    value=links.unresolved.value,
                    allow_blank=False,
                    id="meta-policy",
                )
                yield Label("External Base URL (for unresolved='external')", classes="field-label")
                yield Input(value=links.base_url, id="meta-base-url")
                yield Label(
                    "Plain Suffix (optional, for unresolved='plain')", classes="field-label"
                )
                yield Input(value=links.plain_suffix, id="meta-plain-suffix")
                yield Label("Preface (RST)", classes="field-label")
                yield TextArea(meta.preface, id="meta-preface")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="meta-cancel")
                yield Button("Apply", variant="primary", id="meta-apply")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "meta-cancel":
            self.dismiss(False)
            return
        if event.button.id == "meta-apply":
            name = (
                self.query_one("#meta-name", Input).value.strip() or self.slice_state.metadata.name
            )
            title = self.query_one("#meta-title", Input).value
            subtitle = self.query_one("#meta-subtitle", Input).value
            author = self.query_one("#meta-author", Input).value
            version = self.query_one("#meta-version", Input).value
            structure = StructureMode(str(self.query_one("#meta-structure", Select).value))
            intro = self.query_one("#meta-intro", Checkbox).value
            policy = UnresolvedLinkPolicy(str(self.query_one("#meta-policy", Select).value))
            base_url = self.query_one("#meta-base-url", Input).value.strip()
            plain_suffix = self.query_one("#meta-plain-suffix", Input).value
            preface = self.query_one("#meta-preface", TextArea).text

            self.slice_state.metadata = replace(
                self.slice_state.metadata,
                name=name,
                title=title,
                subtitle=subtitle,
                author=author,
                version=version,
                structure=structure,
                include_intro=intro,
                preface=preface,
            )
            self.slice_state.links = replace(
                self.slice_state.links,
                unresolved=policy,
                base_url=base_url,
                plain_suffix=plain_suffix,
            )
            self.slice_state.dirty = True
            self.dismiss(True)


class GroupModal(ModalScreen[bool]):
    """Modal dialog for creating a virtual group and assigning an outline entry."""

    CSS = """
    GroupModal {
        align: center middle;
    }
    #group-dialog {
        width: 64;
        height: auto;
        border: tall $primary;
        background: $surface;
        padding: 1 2;
    }
    .field-label {
        margin-top: 1;
        color: $text-muted;
    }
    .modal-actions {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    """

    def __init__(self, state: TuiSliceState, outline_idx: int) -> None:
        super().__init__()
        self.slice_state = state
        self.outline_idx = outline_idx

    def compose(self) -> ComposeResult:
        with Vertical(id="group-dialog"):
            yield Label("[bold]Assign / Create Virtual Group[/bold]")
            yield Label("Group ID (blank to ungroup)", classes="field-label")
            yield Input(placeholder="e.g. foundations", id="grp-id")
            yield Label("Group Title", classes="field-label")
            yield Input(placeholder="e.g. Foundations", id="grp-title")
            yield Label("Optional Group Preface", classes="field-label")
            yield Input(placeholder="Introductory text for Part page", id="grp-preface")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="grp-cancel")
                yield Button("Assign", variant="primary", id="grp-apply")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "grp-cancel":
            self.dismiss(False)
            return
        if event.button.id == "grp-apply":
            grp_id = self.query_one("#grp-id", Input).value.strip()
            if not grp_id:
                self.slice_state.assign_outline_group(self.outline_idx, "")
                self.dismiss(True)
                return
            title = self.query_one("#grp-title", Input).value.strip() or grp_id.title()
            preface = self.query_one("#grp-preface", Input).value
            self.slice_state.add_group(grp_id, title, preface)
            self.slice_state.set_structure(StructureMode.CUSTOM)
            self.slice_state.assign_outline_group(self.outline_idx, grp_id)
            self.dismiss(True)


class SaveModal(ModalScreen[Path | None]):
    """Modal dialog showing live TOML preview and saving profile to disk."""

    CSS = """
    SaveModal {
        align: center middle;
    }
    #save-dialog {
        width: 82;
        height: 85%;
        border: tall $primary;
        background: $surface;
        padding: 1 2;
    }
    #save-preview {
        height: 1fr;
        border: round $panel;
        margin-top: 1;
    }
    .modal-actions {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    """

    def __init__(self, state: TuiSliceState) -> None:
        super().__init__()
        self.slice_state = state

    def compose(self) -> ComposeResult:
        preview = self.slice_state.to_toml_preview()
        with Vertical(id="save-dialog"):
            yield Label("[bold]Save Slice Profile (TOML)[/bold]")
            yield Input(value=str(self.slice_state.save_path), id="save-path")
            yield TextArea(preview, read_only=True, id="save-preview")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="save-cancel")
                yield Button("Save", variant="primary", id="save-confirm")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save-cancel":
            self.dismiss(None)
            return
        if event.button.id == "save-confirm":
            raw_path = self.query_one("#save-path", Input).value.strip()
            target = Path(raw_path) if raw_path else self.slice_state.save_path
            saved = self.slice_state.save(target)
            self.dismiss(saved)


class BuildExportModal(ModalScreen[tuple[str, str, str] | None]):
    """Modal dialog to choose a compiled build or standalone source export."""

    CSS = """
    BuildExportModal {
        align: center middle;
    }
    #build-dialog {
        width: 68;
        height: auto;
        border: tall $primary;
        background: $surface;
        padding: 1 2;
    }
    .field-label {
        margin-top: 1;
        color: $text-muted;
    }
    .modal-actions {
        margin-top: 1;
        height: auto;
        align-horizontal: right;
    }
    """

    def __init__(self, state: TuiSliceState) -> None:
        super().__init__()
        self.slice_state = state

    def compose(self) -> ComposeResult:
        default_export = str(
            self.slice_state.project_root / "build" / "export" / self.slice_state.metadata.name
        )
        with Vertical(id="build-dialog"):
            yield Label("[bold]Build or Export Slice[/bold]")
            yield Label("Action", classes="field-label")
            yield Select(
                [
                    ("Build HTML", "html"),
                    ("Build SingleHTML", "singlehtml"),
                    ("Build PDF (LaTeX)", "pdf"),
                    ("Build EPUB3", "epub"),
                    ("Build All Targets", "all"),
                    ("Export Standalone Sphinx Source", "export"),
                ],
                value="html",
                allow_blank=False,
                id="build-action",
            )
            yield Label("Export Destination (used when Action = Export)", classes="field-label")
            yield Input(value=default_export, id="build-export-dir")
            yield Static("", id="build-hint")
            with Horizontal(classes="modal-actions"):
                yield Button("Cancel", id="build-cancel")
                yield Button("Run", variant="primary", id="build-run")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "build-cancel":
            self.dismiss(None)
            return
        if event.button.id == "build-run":
            action = str(self.query_one("#build-action", Select).value)
            dest = self.query_one("#build-export-dir", Input).value.strip()
            self.dismiss((action, dest, "run"))
