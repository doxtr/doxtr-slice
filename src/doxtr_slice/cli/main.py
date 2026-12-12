"""Click + Rich CLI entry point for ``doxtr-slice`` / ``slice``."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table
from rich.tree import Tree

from doxtr_slice import __version__
from doxtr_slice.cli.project import (
    load_project_slice,
    package_slice_zip,
    resolve_project_paths,
    run_direct_sphinx_build,
)
from doxtr_slice.config import list_slice_configs, load_slice_config, save_slice_config
from doxtr_slice.exceptions import SliceError
from doxtr_slice.exporter import export_standalone_project
from doxtr_slice.models import (
    IncludeRule,
    KBIndex,
    LinkPolicyConfig,
    OutputConfig,
    SectionNode,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
)
from doxtr_slice.resolver import audit_slice_plan, resolve_slice_plan
from doxtr_slice.scanner import scan_kb

console = Console()


class SliceGroup(click.Group):
    """Click group mapping :class:`SliceError` and Ctrl-C to clean exit codes."""

    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except SliceError as exc:
            click.echo(f"Error: {exc}", err=True)
            sys.exit(exc.exit_code)
        except KeyboardInterrupt:
            click.echo("Interrupted.", err=True)
            sys.exit(130)


@click.group(cls=SliceGroup)
@click.version_option(version=__version__, prog_name="doxtr-slice")
def cli() -> None:
    """Curate, preview, build, and export subsets of Sphinx/Doxtr knowledge bases."""


def _section_to_dict(sec: SectionNode, max_depth: int | None, cur_depth: int) -> dict[str, Any]:
    children = (
        [_section_to_dict(c, max_depth, cur_depth + 1) for c in sec.children]
        if (max_depth is None or cur_depth < max_depth)
        else []
    )
    return {
        "id": sec.id,
        "slug": sec.slug,
        "path": sec.path,
        "title": sec.title,
        "labels": list(sec.labels),
        "assets": len(sec.assets),
        "children": children,
    }


def _populate_rich_sections(
    branch: Tree,
    sections: tuple[SectionNode, ...],
    *,
    max_depth: int | None,
    cur_depth: int,
    query: str,
) -> None:
    for sec in sections:
        if max_depth is not None and cur_depth > max_depth:
            continue
        matched = not query or query in sec.title.lower() or query in sec.path.lower()
        sub_matched = any(
            query in sub.title.lower() or query in sub.path.lower() for sub in sec.children
        )
        if not matched and not sub_matched:
            continue
        asset_tag = f" [dim]({len(sec.assets)} assets)[/dim]" if sec.assets else ""
        label = f"[cyan]#{sec.path}[/cyan] {sec.title}{asset_tag}"
        child_branch = branch.add(label)
        _populate_rich_sections(
            child_branch,
            sec.children,
            max_depth=max_depth,
            cur_depth=cur_depth + 1,
            query=query,
        )


def _render_kb_tree(index: KBIndex, *, max_depth: int | None, search: str) -> Tree:
    query = search.strip().lower()
    root_node = index.docs.get(index.root_doc)
    root_title = root_node.title if root_node else index.root_doc
    tree = Tree(f"[bold]{root_title}[/bold] [dim]({index.root_doc})[/dim]")

    seen: set[str] = {index.root_doc}

    def _add_doc(parent_branch: Tree, docname: str, depth: int) -> None:
        if max_depth is not None and depth > max_depth:
            return
        doc = index.docs.get(docname)
        if doc is None:
            return
        doc_match = not query or query in doc.title.lower() or query in docname.lower()
        asset_tag = f" [dim]({len(doc.assets)} assets)[/dim]" if doc.assets else ""
        branch = parent_branch.add(f"[bold green]{docname}[/bold green] — {doc.title}{asset_tag}")
        if doc_match or query:
            _populate_rich_sections(
                branch,
                doc.sections,
                max_depth=max_depth,
                cur_depth=depth + 1,
                query=query if not doc_match else "",
            )
        for child_doc in doc.toctree_entries:
            if child_doc not in seen:
                seen.add(child_doc)
                _add_doc(branch, child_doc, depth + 1)

    if root_node is not None:
        for top in root_node.toctree_entries:
            if top not in seen:
                seen.add(top)
                _add_doc(tree, top, 1)

    for docname in sorted(index.docs):
        if docname not in seen:
            seen.add(docname)
            _add_doc(tree, docname, 1)

    return tree


@cli.command()
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--source-dir", type=click.Path(path_type=Path), default=None, help="Sphinx source dir."
)
@click.option("--depth", type=int, default=None, help="Maximum hierarchy depth to display.")
@click.option("--search", default="", help="Filter nodes by title, docname, or section path.")
@click.option("--json", "as_json", is_flag=True, help="Output KB index as JSON.")
def tree(
    project_dir: Path | None,
    source_dir: Path | None,
    depth: int | None,
    search: str,
    as_json: bool,
) -> None:
    """Display the Knowledge Base hierarchy (docs, sections, and target IDs)."""
    _, src = resolve_project_paths(project_dir, source_dir)
    index = scan_kb(src)

    if as_json:
        payload = {
            "srcdir": str(index.srcdir),
            "root_doc": index.root_doc,
            "docs": {
                docname: {
                    "title": doc.title,
                    "toctree_entries": list(doc.toctree_entries),
                    "labels": list(doc.labels),
                    "assets": len(doc.assets),
                    "sections": [_section_to_dict(s, depth, 1) for s in doc.sections],
                }
                for docname, doc in index.docs.items()
            },
        }
        click.echo(json.dumps(payload, indent=2))
        return

    console.print(_render_kb_tree(index, max_depth=depth, search=search))


@cli.command()
@click.argument("name")
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--source-dir", type=click.Path(path_type=Path), default=None, help="Sphinx source dir."
)
@click.option("--title", default="", help="Custom slice document title.")
@click.option(
    "--structure",
    type=click.Choice(["preserve", "custom"]),
    default="preserve",
    show_default=True,
    help="Slice hierarchy mode.",
)
@click.option(
    "--include",
    "includes",
    multiple=True,
    help="Include target docname, glob, or ref:<label> (repeatable).",
)
@click.option(
    "--out", "out_path", type=click.Path(path_type=Path), default=None, help="Output TOML path."
)
@click.option("--force", is_flag=True, help="Overwrite existing profile file.")
def init(
    name: str,
    project_dir: Path | None,
    source_dir: Path | None,
    title: str,
    structure: str,
    includes: tuple[str, ...],
    out_path: Path | None,
    force: bool,
) -> None:
    """Create a new slice configuration TOML file."""
    root, src = resolve_project_paths(project_dir, source_dir)
    target_path = (
        out_path.resolve() if out_path is not None else (root / "slices" / f"{name}.toml").resolve()
    )
    if target_path.exists() and not force:
        raise SliceError(f"Profile already exists: {target_path}. Pass --force to overwrite.")

    selected_targets = list(includes)
    if not selected_targets:
        index = scan_kb(src)
        candidates = [d for d in index.root_order if d != index.root_doc]
        if candidates:
            selected_targets = [candidates[0]]
        else:
            selected_targets = [index.root_doc]

    cfg = SliceConfig(
        schema_version=1,
        slice=SliceMetadata(
            name=name,
            title=title or name.replace("-", " ").title(),
            structure=StructureMode(structure),
        ),
        links=LinkPolicyConfig(unresolved=UnresolvedLinkPolicy.PLAIN),
        output=OutputConfig(),
        includes=tuple(IncludeRule(target=t) for t in selected_targets),
    )
    saved = save_slice_config(cfg, target_path)
    click.echo(f"Created slice configuration: {saved}")


@cli.command("list")
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--slices-dir", default="slices", show_default=True, help="Directory holding slice TOML files."
)
@click.option("--json", "as_json", is_flag=True, help="Output profiles as JSON.")
def list_profiles(project_dir: Path | None, slices_dir: str, as_json: bool) -> None:
    """List saved slice profiles in the project."""
    root = (project_dir or Path.cwd()).resolve()
    paths = list_slice_configs(root, slices_dir=slices_dir)

    rows: list[dict[str, Any]] = []
    for p in paths:
        cfg = load_slice_config(p)
        rows.append(
            {
                "name": cfg.slice.name,
                "title": cfg.slice.title,
                "structure": cfg.slice.structure.value,
                "policy": cfg.links.unresolved.value,
                "includes": len(cfg.includes) + sum(len(g.includes) for g in cfg.groups),
                "path": str(p),
            }
        )

    if as_json:
        click.echo(json.dumps(rows, indent=2))
        return

    if not rows:
        click.echo(f"No slice profiles found in {root / slices_dir}.")
        return

    table = Table(title=f"Slice Profiles ({root / slices_dir})")
    table.add_column("Name", style="cyan")
    table.add_column("Title")
    table.add_column("Structure")
    table.add_column("Links")
    table.add_column("Includes", justify="right")
    table.add_column("File")
    for row in rows:
        table.add_row(
            row["name"],
            row["title"] or "-",
            row["structure"],
            row["policy"],
            str(row["includes"]),
            row["path"],
        )
    console.print(table)


@cli.command()
@click.argument("profile")
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--source-dir", type=click.Path(path_type=Path), default=None, help="Sphinx source dir."
)
@click.option("--json", "as_json", is_flag=True, help="Output inspection summary as JSON.")
def inspect(
    profile: str,
    project_dir: Path | None,
    source_dir: Path | None,
    as_json: bool,
) -> None:
    """Audit a slice profile: kept documents, assets, and unresolved cross-references."""
    root, src = resolve_project_paths(project_dir, source_dir)
    cfg_path, cfg = load_project_slice(profile, root)
    index = scan_kb(src)
    plan = resolve_slice_plan(cfg, index)
    audit = audit_slice_plan(plan, index)

    if as_json:
        payload = {
            "config_path": str(cfg_path),
            "slice_name": cfg.slice.name,
            "structure": cfg.slice.structure.value,
            "kept_docs": list(audit.kept_docs),
            "partial_docs": list(audit.partial_docs),
            "auto_included_docs": list(audit.auto_included_docs),
            "assets": [asdict(a) for a in audit.assets],
            "unresolved_refs": [asdict(r) for r in audit.unresolved_refs],
            "warnings": list(audit.warnings),
        }
        click.echo(json.dumps(payload, indent=2))
        return

    console.print(f"[bold]Slice:[/bold] {cfg.slice.name} ({cfg_path})")
    console.print(
        f"[bold]Structure:[/bold] {cfg.slice.structure.value} | "
        f"[bold]Link Policy:[/bold] {cfg.links.unresolved.value}"
    )
    console.print(
        f"[bold]Kept Docs:[/bold] {len(audit.kept_docs)} "
        f"({len(audit.partial_docs)} partial, {len(audit.auto_included_docs)} auto-included) | "
        f"[bold]Assets:[/bold] {len(audit.assets)} | "
        f"[bold]Unresolved Refs:[/bold] {len(audit.unresolved_refs)}"
    )

    doc_table = Table(title="Selected Documents")
    doc_table.add_column("Document", style="green")
    doc_table.add_column("Mode")
    doc_table.add_column("Sections / Notes")
    for docname in audit.kept_docs:
        spec = plan.doc_specs[docname]
        mode = "full" if spec.full_doc else "partial"
        if spec.is_ancestor_only:
            mode = "ancestor"
        elif spec.is_auto_included:
            mode = f"{mode}+auto"
        notes = (
            ", ".join(spec.keep_section_paths)
            if spec.keep_section_paths
            else ("all sections" if spec.full_doc else "-")
        )
        doc_table.add_row(docname, mode, notes)
    console.print(doc_table)

    if audit.unresolved_refs:
        ref_table = Table(title="Unresolved Outgoing References")
        ref_table.add_column("Source", style="yellow")
        ref_table.add_column("Target")
        ref_table.add_column("Action")
        ref_table.add_column("Rendered Value")
        for rec in audit.unresolved_refs:
            ref_table.add_row(
                f"{rec.source_doc}:{rec.source_line or '?'}",
                f"{rec.reftype}:{rec.reftarget}",
                rec.action,
                rec.resolved_value,
            )
        console.print(ref_table)

    for warn in audit.warnings:
        console.print(f"[yellow]Warning:[/yellow] {warn}")


@cli.command()
@click.argument("profile")
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--source-dir", type=click.Path(path_type=Path), default=None, help="Sphinx source dir."
)
@click.option(
    "--format",
    "formats",
    multiple=True,
    help="Target format(s): html, singlehtml, pdf, pdf-light, pdf-dark, epub, all.",
)
@click.option("--builder", "builders", multiple=True, help="Additional Sphinx builder(s).")
@click.option(
    "--output-dir", type=click.Path(path_type=Path), default=None, help="Override build directory."
)
@click.option("--clean", is_flag=True, help="Clean slice build directory first.")
@click.option("--verify", is_flag=True, help="Run doxtr-cli verification checks when available.")
@click.option(
    "--zip", "zip_bundle", is_flag=True, help="Create <slice_name>.zip distributable archive."
)
def build(
    profile: str,
    project_dir: Path | None,
    source_dir: Path | None,
    formats: tuple[str, ...],
    builders: tuple[str, ...],
    output_dir: Path | None,
    clean: bool,
    verify: bool,
    zip_bundle: bool,
) -> None:
    """Compile a slice into HTML, PDF, EPUB3, or any Sphinx builder output."""
    root, src = resolve_project_paths(project_dir, source_dir)
    cfg_path, cfg = load_project_slice(profile, root)

    doxtr_toml = root / "doxtr.toml"
    use_doxtr_cli = doxtr_toml.is_file()
    build_root: Path | None = None

    if use_doxtr_cli:
        try:
            from doxtr_cli.builders import VALID_BUILD_TARGETS, run_build
            from doxtr_cli.config import load_config as load_doxtr_config

            doxtr_cfg = load_doxtr_config(project_dir=root)
            cli_targets: list[str] = []
            extra_builders: list[str] = list(builders)
            for fmt in formats:
                low = fmt.strip().lower()
                if low in VALID_BUILD_TARGETS:
                    cli_targets.append(low)
                elif low:
                    extra_builders.append(low)

            skip_html = False
            skip_pdf = False
            skip_epub = False
            if extra_builders and not cli_targets:
                skip_html = True
                skip_pdf = True
                skip_epub = True

            report = run_build(
                doxtr_cfg,
                targets=cli_targets,
                builders=extra_builders,
                clean=clean,
                verify=verify,
                skip_html=skip_html,
                skip_pdf=skip_pdf,
                skip_epub=skip_epub,
                output_dir=output_dir,
                slice_ref=str(cfg_path),
                output_fn=click.echo,
            )
            if output_dir is not None:
                build_root = output_dir.resolve()
            elif report.html_dir is not None:
                build_root = report.html_dir.parent
            elif report.light_pdf is not None:
                build_root = report.light_pdf.parent.parent
            elif report.extra_builder_dirs:
                build_root = next(iter(report.extra_builder_dirs.values())).parent
        except ImportError:
            use_doxtr_cli = False

    if not use_doxtr_cli:
        build_root = run_direct_sphinx_build(
            project_root=root,
            source_dir=src,
            slice_cfg_path=cfg_path,
            slice_cfg=cfg,
            formats=formats or ("html",),
            builders=builders,
            output_dir=output_dir,
            clean=clean,
        )

    if zip_bundle and build_root is not None:
        zip_path = package_slice_zip(build_root, cfg.slice.name)
        click.echo(f"Packaged archive: {zip_path}")
    elif build_root is not None:
        click.echo(f"Slice build completed in: {build_root}")


@cli.command()
@click.argument("profile")
@click.option(
    "--out",
    "out_dir",
    type=click.Path(path_type=Path),
    required=True,
    help="Destination directory for exported standalone Sphinx project.",
)
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--source-dir", type=click.Path(path_type=Path), default=None, help="Sphinx source dir."
)
@click.option("--overwrite", is_flag=True, help="Replace destination directory if non-empty.")
@click.option(
    "--no-sphinx-deps",
    is_flag=True,
    help="Skip Sphinx dependency pass and use static asset scanning only.",
)
def export(
    profile: str,
    out_dir: Path,
    project_dir: Path | None,
    source_dir: Path | None,
    overwrite: bool,
    no_sphinx_deps: bool,
) -> None:
    """Export a slice into a standalone, editable Sphinx source project."""
    root, src = resolve_project_paths(project_dir, source_dir)
    _, cfg = load_project_slice(profile, root)
    result = export_standalone_project(
        cfg,
        root,
        src,
        out_dir,
        overwrite=overwrite,
        use_sphinx_deps=not no_sphinx_deps,
    )
    click.echo(
        f"Exported standalone project to {result.out_dir} "
        f"({len(result.files_written)} files, {len(result.assets_copied)} assets)."
    )
    for warn in result.warnings:
        click.echo(f"Warning: {warn}", err=True)


@cli.command()
@click.argument("profile", required=False, default=None)
@click.option("--project-dir", type=click.Path(path_type=Path), default=None, help="Project root.")
@click.option(
    "--source-dir", type=click.Path(path_type=Path), default=None, help="Sphinx source dir."
)
def tui(
    profile: str | None,
    project_dir: Path | None,
    source_dir: Path | None,
) -> None:
    """Launch the interactive Textual TUI for curating slice configurations."""
    from doxtr_slice.cli.tui import TEXTUAL_AVAILABLE

    if not TEXTUAL_AVAILABLE:
        click.echo(
            'Textual is required for the TUI. Install with: pip install "doxtr-slice[tui]"',
            err=True,
        )
        sys.exit(2)

    root, src = resolve_project_paths(project_dir, source_dir)
    index = scan_kb(src)

    loaded_cfg: SliceConfig | None = None
    save_path: Path | None = None
    if profile:
        save_path, loaded_cfg = load_project_slice(profile, root)

    from doxtr_slice.cli.tui.app import SliceTuiApp
    from doxtr_slice.cli.tui.state import TuiSliceState

    state = TuiSliceState.from_index(
        index,
        project_root=root,
        config=loaded_cfg,
        save_path=save_path,
    )
    app = SliceTuiApp(state)
    app.run()


def main() -> None:
    """Console entry point for ``doxtr-slice`` and ``slice``."""
    cli()
