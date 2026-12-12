"""Pure, headless-testable TUI state engine (zero Textual imports)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from doxtr_slice.config import config_to_toml_string, save_slice_config
from doxtr_slice.exceptions import SliceConfigError
from doxtr_slice.models import (
    DocNode,
    GroupSpec,
    IncludeRule,
    KBIndex,
    LinkPolicyConfig,
    OutputConfig,
    SectionNode,
    SliceAudit,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
    UnresolvedRefRecord,
)
from doxtr_slice.resolver import audit_slice_plan, resolve_slice_plan


class CheckState(str, Enum):
    """Tri-state checkbox state for KB tree nodes."""

    UNCHECKED = "unchecked"
    PARTIAL = "partial"
    CHECKED = "checked"


@dataclass
class DocSelection:
    """Mutable selection state for one KB document."""

    full_doc: bool = False
    section_paths: set[str] | None = None
    include_intro: bool | None = None
    title_override: str = ""

    def __post_init__(self) -> None:
        if self.section_paths is None:
            self.section_paths = set()


@dataclass
class OutlineItem:
    """Ordered document entry inside the resulting slice outline."""

    docname: str
    group_id: str = ""


@dataclass
class MutableGroup:
    """Editable group container in ``structure = 'custom'`` mode."""

    id: str
    title: str
    preface: str = ""


def _find_section_by_path(sections: tuple[SectionNode, ...], target: str) -> SectionNode | None:
    for sec in sections:
        if sec.path == target:
            return sec
        hit = _find_section_by_path(sec.children, target)
        if hit is not None:
            return hit
    return None


def _ancestor_paths(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


class TuiSliceState:
    """Pure state model powering :class:`SliceTuiApp`."""

    def __init__(
        self,
        *,
        index: KBIndex,
        project_root: Path,
        save_path: Path | None = None,
        metadata: SliceMetadata | None = None,
        links: LinkPolicyConfig | None = None,
        output: OutputConfig | None = None,
    ) -> None:
        self.index = index
        self.project_root = project_root.resolve()
        self.metadata = metadata or SliceMetadata(
            name="custom-slice",
            title="Curated Documentation Slice",
            structure=StructureMode.CUSTOM,
        )
        self.links = links or LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.PLAIN)
        self.output = output or OutputConfig()
        self.save_path = (
            save_path.resolve()
            if save_path is not None
            else (self.project_root / "slices" / f"{self.metadata.name}.toml")
        )
        self.selections: dict[str, DocSelection] = {}
        self.outline: list[OutlineItem] = []
        self.groups: list[MutableGroup] = []
        self.search_query: str = ""
        self.focused_doc: str = index.root_doc
        self.focused_section: str = ""
        self.selected_outline_idx: int = 0
        self.dirty: bool = False

    @classmethod
    def from_index(
        cls,
        index: KBIndex,
        *,
        project_root: Path,
        config: SliceConfig | None = None,
        save_path: Path | None = None,
    ) -> TuiSliceState:
        """Build TUI state from *index* and optional loaded *config*."""
        state = cls(
            index=index,
            project_root=project_root,
            save_path=save_path or (config.source_path if config else None),
            metadata=config.slice if config else None,
            links=config.links if config else None,
            output=config.output if config else None,
        )
        if config is None:
            return state

        plan = resolve_slice_plan(config, index)
        for grp in config.groups:
            state.groups.append(MutableGroup(id=grp.id, title=grp.title, preface=grp.preface))

        group_lookup: dict[str, str] = {}
        for grp in config.groups:
            for rule in grp.includes:
                norm = rule.target.lstrip("/")
                if norm in plan.doc_specs:
                    group_lookup[norm] = grp.id

        for docname in plan.kept_docs:
            spec = plan.doc_specs[docname]
            if spec.is_ancestor_only or spec.is_auto_included:
                continue
            intro_val = (
                spec.include_intro if spec.include_intro != config.slice.include_intro else None
            )
            state.selections[docname] = DocSelection(
                full_doc=spec.full_doc,
                section_paths=set(spec.keep_section_paths),
                include_intro=intro_val,
                title_override=spec.title_override,
            )
            state.outline.append(
                OutlineItem(docname=docname, group_id=group_lookup.get(docname, ""))
            )
        state.dirty = False
        return state

    def effective_intro(self, docname: str) -> bool:
        """Return effective ``include_intro`` setting for *docname*."""
        sel = self.selections.get(docname)
        if sel is not None and sel.include_intro is not None:
            return sel.include_intro
        return self.metadata.include_intro

    def toggle_intro(self, docname: str) -> bool:
        """Toggle per-document ``include_intro`` flag and return the new setting."""
        sel = self.selections.get(docname)
        cur = self.effective_intro(docname)
        new_val = not cur
        if sel is None:
            sel = DocSelection(full_doc=False, include_intro=new_val)
            self.selections[docname] = sel
        else:
            sel.include_intro = new_val
        self.dirty = True
        return new_val

    def node_check_state(self, docname: str, section_path: str = "") -> CheckState:
        """Compute tri-state check status for a document or section node."""
        sel = self.selections.get(docname)
        if sel is None:
            return CheckState.UNCHECKED

        selected_paths = sel.section_paths or set()
        if not section_path:
            if sel.full_doc:
                return CheckState.CHECKED
            return CheckState.PARTIAL if selected_paths else CheckState.UNCHECKED

        if sel.full_doc:
            return CheckState.CHECKED
        if any(section_path == p or section_path.startswith(f"{p}/") for p in selected_paths):
            return CheckState.CHECKED
        if any(p.startswith(f"{section_path}/") for p in selected_paths):
            return CheckState.PARTIAL
        return CheckState.UNCHECKED

    def _ensure_outline_entry(self, docname: str) -> None:
        if all(item.docname != docname for item in self.outline):
            self.outline.append(OutlineItem(docname=docname))

    def _remove_outline_entry(self, docname: str) -> None:
        self.outline = [item for item in self.outline if item.docname != docname]
        if self.selected_outline_idx >= len(self.outline):
            self.selected_outline_idx = max(0, len(self.outline) - 1)

    def toggle_node(self, docname: str, section_path: str = "") -> CheckState:
        """Toggle selection on a document (``section_path=''``) or section."""
        if docname not in self.index.docs or docname == self.index.root_doc:
            return CheckState.UNCHECKED

        doc: DocNode = self.index.docs[docname]
        cur_state = self.node_check_state(docname, section_path)

        if not section_path:
            if cur_state == CheckState.CHECKED:
                self.selections.pop(docname, None)
                self._remove_outline_entry(docname)
                self.dirty = True
                return CheckState.UNCHECKED
            existing = self.selections.get(docname)
            intro_override = existing.include_intro if existing else None
            self.selections[docname] = DocSelection(
                full_doc=True,
                section_paths=set(),
                include_intro=intro_override,
            )
            self._ensure_outline_entry(docname)
            self.dirty = True
            return CheckState.CHECKED

        # Toggling a section inside *docname*.
        sel = self.selections.get(docname)
        if sel is None:
            sel = DocSelection(full_doc=False, section_paths=set())
            self.selections[docname] = sel

        assert sel.section_paths is not None

        if cur_state == CheckState.CHECKED:
            # Expand full_doc or selected ancestor into siblings before unchecking target.
            if sel.full_doc:
                sel.full_doc = False
                sel.section_paths = {s.path for s in doc.sections}
            for anc_path in _ancestor_paths(section_path):
                if anc_path in sel.section_paths:
                    sel.section_paths.remove(anc_path)
                    anc_node = _find_section_by_path(doc.sections, anc_path)
                    if anc_node is not None:
                        for ch in anc_node.children:
                            sel.section_paths.add(ch.path)
            sel.section_paths.discard(section_path)
            # Also drop any selected descendants under section_path.
            sel.section_paths = {
                p for p in sel.section_paths if not p.startswith(f"{section_path}/")
            }
            if not sel.section_paths:
                self.selections.pop(docname, None)
                self._remove_outline_entry(docname)
                self.dirty = True
                return CheckState.UNCHECKED
            self._ensure_outline_entry(docname)
            self.dirty = True
            return CheckState.UNCHECKED

        # Currently UNCHECKED or PARTIAL -> select section_path.
        sel.full_doc = False
        sel.section_paths = {p for p in sel.section_paths if not p.startswith(f"{section_path}/")}
        sel.section_paths.add(section_path)
        self._ensure_outline_entry(docname)
        self.dirty = True
        return CheckState.CHECKED

    def set_structure(self, mode: StructureMode) -> None:
        """Switch between ``preserve`` and ``custom`` modes."""
        if self.metadata.structure != mode:
            self.metadata = replace(self.metadata, structure=mode)
            self.dirty = True

    def move_outline_item(self, index: int, delta: int) -> int:
        """Move outline entry at *index* by *delta* (-1 or +1) in custom mode."""
        if not self.outline:
            return 0
        target = index + delta
        if index < 0 or index >= len(self.outline) or target < 0 or target >= len(self.outline):
            return index
        self.outline[index], self.outline[target] = self.outline[target], self.outline[index]
        self.selected_outline_idx = target
        self.dirty = True
        return target

    def remove_outline_item(self, index: int) -> None:
        """Remove outline item at *index* and deselect its document."""
        if index < 0 or index >= len(self.outline):
            return
        removed = self.outline.pop(index)
        self.selections.pop(removed.docname, None)
        if self.selected_outline_idx >= len(self.outline):
            self.selected_outline_idx = max(0, len(self.outline) - 1)
        self.dirty = True

    def add_group(self, group_id: str, title: str, preface: str = "") -> MutableGroup:
        """Create or update a virtual group."""
        clean_id = group_id.strip()
        if not clean_id:
            raise SliceConfigError("Group ID must not be empty.")
        for grp in self.groups:
            if grp.id == clean_id:
                grp.title = title.strip() or grp.title
                grp.preface = preface
                self.dirty = True
                return grp
        created = MutableGroup(id=clean_id, title=title.strip() or clean_id, preface=preface)
        self.groups.append(created)
        self.dirty = True
        return created

    def assign_outline_group(self, index: int, group_id: str) -> None:
        """Assign outline entry at *index* to *group_id* (empty for top-level)."""
        if 0 <= index < len(self.outline):
            self.outline[index].group_id = group_id
            self.dirty = True

    def add_unresolved_target(self, record: UnresolvedRefRecord) -> bool:
        """Include the target document of *record* in the selection."""
        t_doc = record.target_doc
        if not t_doc or t_doc not in self.index.docs or t_doc == self.index.root_doc:
            return False
        if self.node_check_state(t_doc) == CheckState.UNCHECKED:
            self.toggle_node(t_doc, "")
            return True
        return False

    def has_selection(self) -> bool:
        """Return True if at least one document or section is selected."""
        return any(sel.full_doc or bool(sel.section_paths) for sel in self.selections.values())

    def _build_include_rule(self, docname: str) -> IncludeRule:
        sel = self.selections[docname]
        sections = () if sel.full_doc else tuple(sorted(sel.section_paths or ()))
        return IncludeRule(
            target=docname,
            sections=sections,
            include_children=False if sel.full_doc else None,
            include_intro=sel.include_intro,
            title=sel.title_override,
        )

    def to_slice_config(self) -> SliceConfig:
        """Compile current TUI selections into a validated :class:`SliceConfig`."""
        if not self.has_selection():
            raise SliceConfigError(
                "Select at least one document or section before building or saving."
            )

        top_includes: list[IncludeRule] = []
        group_rules: dict[str, list[IncludeRule]] = {g.id: [] for g in self.groups}

        for item in self.outline:
            sel = self.selections.get(item.docname)
            if sel is None or (not sel.full_doc and not sel.section_paths):
                continue
            rule = self._build_include_rule(item.docname)
            if (
                self.metadata.structure == StructureMode.CUSTOM
                and item.group_id
                and item.group_id in group_rules
            ):
                group_rules[item.group_id].append(rule)
            else:
                top_includes.append(rule)

        built_groups = tuple(
            GroupSpec(
                id=g.id,
                title=g.title,
                preface=g.preface,
                includes=tuple(group_rules[g.id]),
            )
            for g in self.groups
            if group_rules.get(g.id)
        )

        return SliceConfig(
            schema_version=1,
            slice=self.metadata,
            links=self.links,
            output=self.output,
            includes=tuple(top_includes),
            groups=built_groups,
            source_path=self.save_path,
        )

    def to_toml_preview(self) -> str:
        """Render current selection as TOML string (or comment placeholder if empty)."""
        if not self.has_selection():
            return "# Select at least one document or section to generate slice TOML.\n"
        return config_to_toml_string(self.to_slice_config())

    def compute_audit(self) -> SliceAudit | None:
        """Return live :class:`SliceAudit` for the current selection, or ``None`` if empty."""
        if not self.has_selection():
            return None
        cfg = self.to_slice_config()
        plan = resolve_slice_plan(cfg, self.index)
        return audit_slice_plan(plan, self.index)

    def save(self, path: Path | None = None) -> Path:
        """Persist current selection to TOML and clear dirty flag."""
        target = (path or self.save_path).resolve()
        cfg = self.to_slice_config()
        saved = save_slice_config(cfg, target)
        self.save_path = saved
        self.dirty = False
        return saved
