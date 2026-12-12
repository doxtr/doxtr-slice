# doxtr-slice

Extract arbitrary combinations of parts, chapters, documents, sections, and subsections from a Sphinx or Doxtr knowledge base into a self-contained site, PDF, EPUB3, or standalone Sphinx source project.

## Features

- **Compiled Slicing (`doxtr build --slice <profile>` / `doxtr-slice build <profile>`)**: Filters Sphinx doctrees in-flight before domains, images, downloads, and TOC collectors run, automatically preserving all referenced images, tables, diagrams (D2, Draw.io, PlantUML), `doxtr-smart-table`, `doxtr-roadmap`, `doxtr-xlink`, BibTeX, and Doxtr light/dark HTML, PDF, and EPUB themes.
- **Standalone Source Export (`doxtr-slice export <profile> --out <dir>`)**: Line-accurate `.rst` and MyST `.md` section slicing with automatic collection of referenced assets, light/dark companions, includes, `.xlink`, `.bib`, `_static/`, and `_templates/`, generating a runnable `conf.py` and `doxtr.toml`.
- **Flexible Structure**: Preserve original Part/Chapter hierarchy (`structure = "preserve"`) or define custom ordering and virtual Part/Chapter groups (`structure = "custom"` + `[[group]]`), custom titles, prefaces, and `include_intro` control.
- **Configurable Cross-Reference Policies**: Handle references to unselected sections via `plain` (human title fallback + report), `external` (rewrite to `base_url`), `auto_include` (transitive dependency closure), `warn`, or `error`.
- **Interactive TUI (`doxtr-slice tui`)**: Browse the KB tree with tri-state selection, toggle intros, reorder/group custom outlines, audit unresolved links live, write/load TOML profiles, and trigger builds or exports.

## Installation

```bash
# Sphinx extension & core slicer
pip install doxtr-slice

# With CLI (`doxtr-slice` / `slice`)
pip install "doxtr-slice[cli]"

# With CLI and interactive Textual TUI
pip install "doxtr-slice[cli,tui]"
```

## Quick Start

```bash
# Inspect your knowledge base hierarchy
doxtr-slice tree

# Launch interactive TUI to curate a slice and save slices/mpls-primer.toml
doxtr-slice tui

# Or create a starter TOML config
doxtr-slice init mpls-primer --include software-dev/intro-programming

# Build HTML, light/dark PDF, and EPUB3 via doxtr-cli
doxtr build --slice mpls-primer --verify

# Or export a standalone editable Sphinx source project
doxtr-slice export mpls-primer --out ./dist/mpls-primer
```
