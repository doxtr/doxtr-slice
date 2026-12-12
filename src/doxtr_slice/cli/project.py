"""Project root/source path discovery and direct Sphinx build runner."""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

from doxtr_slice.config import discover_slice_config, load_slice_config
from doxtr_slice.exceptions import SliceConfigError, SliceError
from doxtr_slice.models import SliceConfig
from doxtr_slice.sphinx_ext.shim import create_conf_shim

if TYPE_CHECKING:
    from collections.abc import Sequence

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


def _read_doxtr_toml(project_root: Path) -> dict[str, object]:
    toml_path = project_root / "doxtr.toml"
    if not toml_path.is_file():
        return {}
    try:
        with toml_path.open("rb") as fh:
            data = tomllib.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def resolve_project_paths(
    project_dir: Path | None = None,
    source_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Resolve ``(project_root, source_dir)`` for a Sphinx or Doxtr documentation repo."""
    root = (project_dir or Path.cwd()).resolve()
    if not root.is_dir():
        raise SliceConfigError(f"Project directory does not exist: {root}")

    if source_dir is not None:
        src = (source_dir if source_dir.is_absolute() else (root / source_dir)).resolve()
        if not src.is_dir():
            raise SliceConfigError(f"Source directory does not exist: {src}")
        return root, src

    doxtr_data = _read_doxtr_toml(root)
    proj_tbl = doxtr_data.get("project")
    if isinstance(proj_tbl, dict):
        configured_src = proj_tbl.get("source_dir")
        if isinstance(configured_src, str) and configured_src.strip():
            cand = (root / configured_src.strip()).resolve()
            if cand.is_dir():
                return root, cand

    for rel in ("source", "docs", "."):
        cand = (root / rel).resolve()
        if (cand / "conf.py").is_file():
            return root, cand

    default_source = (root / "source").resolve()
    if default_source.is_dir():
        return root, default_source
    raise SliceConfigError(
        f"Could not locate Sphinx conf.py under '{root}' (checked source/, docs/, and root). "
        "Pass --source-dir explicitly."
    )


def load_project_slice(
    profile: str,
    project_root: Path,
) -> tuple[Path, SliceConfig]:
    """Discover and parse *profile* inside *project_root*."""
    doxtr_data = _read_doxtr_toml(project_root)
    slices_tbl = doxtr_data.get("slices")
    slices_dir = "slices"
    if isinstance(slices_tbl, dict):
        raw_dir = slices_tbl.get("directory")
        if isinstance(raw_dir, str) and raw_dir.strip():
            slices_dir = raw_dir.strip()

    cfg_path = discover_slice_config(profile, project_root, slices_dir=slices_dir)
    return cfg_path, load_slice_config(cfg_path)


def package_slice_zip(build_root: Path, slice_name: str) -> Path:
    """Package built deliverables under *build_root* into ``<slice_name>.zip``."""
    zip_path = build_root / f"{slice_name}.zip"
    skip_prefixes = (".slice-conf", "doctrees", "latex-light", "latex-dark", "epub-")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(build_root.rglob("*")):
            if not item.is_file() or item.resolve() == zip_path.resolve():
                continue
            rel = item.relative_to(build_root)
            top = rel.parts[0] if rel.parts else ""
            if top.startswith(skip_prefixes):
                continue
            zf.write(item, rel.as_posix())
    return zip_path


def run_direct_sphinx_build(
    *,
    project_root: Path,
    source_dir: Path,
    slice_cfg_path: Path,
    slice_cfg: SliceConfig,
    formats: Sequence[str],
    builders: Sequence[str],
    output_dir: Path | None,
    clean: bool,
) -> Path:
    """Run ``sphinx-build`` directly for plain Sphinx projects (without ``doxtr-cli``)."""
    sphinx_bin = shutil.which("sphinx-build")
    if not sphinx_bin:
        raise SliceError("Required executable 'sphinx-build' not found on PATH.")

    build_root = (
        output_dir.resolve()
        if output_dir is not None
        else (project_root / "build" / "slices" / slice_cfg.slice.name).resolve()
    )
    if clean and build_root.exists():
        if project_root.is_relative_to(build_root) or source_dir.is_relative_to(build_root):
            raise SliceConfigError(f"Refusing to remove unsafe build dir: {build_root}")
        shutil.rmtree(build_root)
    build_root.mkdir(parents=True, exist_ok=True)

    conf_dir = create_conf_shim(source_dir, build_root / ".slice-conf")

    target_builders: list[str] = []
    for fmt in formats:
        low = fmt.strip().lower()
        if low == "all":
            for b in ("html", "epub", "latex"):
                if b not in target_builders:
                    target_builders.append(b)
        elif low in {"pdf", "pdf-light", "pdf-dark"}:
            if "latex" not in target_builders:
                target_builders.append("latex")
        elif low and low not in target_builders:
            target_builders.append(low)

    for b in builders:
        clean_b = b.strip()
        if clean_b and clean_b not in target_builders:
            target_builders.append(clean_b)

    if not target_builders:
        target_builders = ["html"]

    for b_name in target_builders:
        out_sub = build_root / b_name
        doctree_sub = build_root / f"doctrees-{b_name}"
        out_sub.mkdir(parents=True, exist_ok=True)
        cmd = [
            sphinx_bin,
            "-b",
            b_name,
            "-d",
            str(doctree_sub),
        ]
        if conf_dir != source_dir:
            cmd.extend(["-c", str(conf_dir)])
        cmd.extend(
            [
                "-D",
                f"slice_config={slice_cfg_path.resolve()}",
                str(source_dir),
                str(out_sub),
            ]
        )
        proc = subprocess.run(
            cmd, cwd=str(project_root), capture_output=True, text=True, check=False
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
            raise SliceError(f"Sphinx build ({b_name}) failed: {detail}")

        if b_name == "latex":
            make_bin = shutil.which("make")
            if make_bin:
                make_proc = subprocess.run(
                    [make_bin, "-C", str(out_sub), "all-pdf", "LATEXOPTS=-interaction=nonstopmode"],
                    cwd=str(project_root),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if make_proc.returncode != 0:
                    detail = (
                        make_proc.stderr.strip()
                        or make_proc.stdout.strip()
                        or f"exit {make_proc.returncode}"
                    )
                    raise SliceError(f"LaTeX PDF build failed: {detail}")

    return build_root
