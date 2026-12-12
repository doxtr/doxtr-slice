"""Click CliRunner tests for ``doxtr-slice`` commands."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from click.testing import CliRunner

from doxtr_slice.cli.main import cli


def test_cli_tree_init_list_inspect_build_export(kb_project: Path, tmp_path: Path) -> None:
    runner = CliRunner()

    # 1. tree --json
    res_tree = runner.invoke(cli, ["tree", "--project-dir", str(kb_project), "--json"])
    assert res_tree.exit_code == 0, res_tree.output
    tree_data = json.loads(res_tree.output)
    assert "networking/intro-networking" in tree_data["docs"]

    # Rich tree view
    res_rich = runner.invoke(
        cli, ["tree", "--project-dir", str(kb_project), "--depth", "3", "--search", "MPLS"]
    )
    assert res_rich.exit_code == 0
    assert "intro-mpls" in res_rich.output

    # 2. init
    res_init = runner.invoke(
        cli,
        [
            "init",
            "primer",
            "--project-dir",
            str(kb_project),
            "--structure",
            "custom",
            "--include",
            "networking/routing/intro-mpls",
        ],
    )
    assert res_init.exit_code == 0, res_init.output
    assert (kb_project / "slices" / "primer.toml").is_file()

    # init --force overwrites cleanly
    res_force = runner.invoke(
        cli,
        [
            "init",
            "primer",
            "--project-dir",
            str(kb_project),
            "--force",
        ],
    )
    assert res_force.exit_code == 0
    # Re-write with custom include for remaining checks
    runner.invoke(
        cli,
        [
            "init",
            "primer",
            "--project-dir",
            str(kb_project),
            "--structure",
            "custom",
            "--include",
            "networking/routing/intro-mpls",
            "--force",
        ],
    )

    # 3. list --json and Rich table
    res_list = runner.invoke(cli, ["list", "--project-dir", str(kb_project), "--json"])
    assert res_list.exit_code == 0
    profiles = json.loads(res_list.output)
    assert len(profiles) == 1 and profiles[0]["name"] == "primer"
    res_list_rich = runner.invoke(cli, ["list", "--project-dir", str(kb_project)])
    assert res_list_rich.exit_code == 0 and "primer" in res_list_rich.output

    # 4. inspect --json and Rich table
    res_inspect = runner.invoke(
        cli, ["inspect", "primer", "--project-dir", str(kb_project), "--json"]
    )
    assert res_inspect.exit_code == 0
    audit = json.loads(res_inspect.output)
    assert "networking/routing/intro-mpls" in audit["kept_docs"]
    res_inspect_rich = runner.invoke(cli, ["inspect", "primer", "--project-dir", str(kb_project)])
    assert res_inspect_rich.exit_code == 0 and "Selected Documents" in res_inspect_rich.output

    # Missing profile fails cleanly with exit code 2
    res_missing = runner.invoke(cli, ["inspect", "nope", "--project-dir", str(kb_project)])
    assert res_missing.exit_code == 2

    # 5. build --format html --zip
    res_build = runner.invoke(
        cli,
        ["build", "primer", "--project-dir", str(kb_project), "--format", "html", "--zip"],
    )
    assert res_build.exit_code == 0, res_build.output
    zip_path = kb_project / "build" / "slices" / "primer" / "primer.zip"
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path) as zf:
        assert any(n.endswith("html/index.html") for n in zf.namelist())

    # 6. export
    export_dir = tmp_path / "cli_export"
    res_export = runner.invoke(
        cli,
        [
            "export",
            "primer",
            "--project-dir",
            str(kb_project),
            "--out",
            str(export_dir),
        ],
    )
    assert res_export.exit_code == 0, res_export.output
    assert (export_dir / "source" / "networking" / "routing" / "intro-mpls.rst").is_file()

    # 7. direct build --format singlehtml --clean
    res_single = runner.invoke(
        cli,
        [
            "build",
            "primer",
            "--project-dir",
            str(kb_project),
            "--format",
            "singlehtml",
            "--clean",
        ],
    )
    assert res_single.exit_code == 0, res_single.output
    assert (kb_project / "build" / "slices" / "primer" / "singlehtml" / "index.html").is_file()

    # 8. doxtr.toml project build delegation via doxtr-slice build
    (kb_project / "doxtr.toml").write_text(
        """
[project]
name = "kb"
source_dir = "source"
build_dir = "build"

[pdf]
light = false
dark = false

[epub]
enabled = false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    res_doxtr_build = runner.invoke(
        cli,
        ["build", "primer", "--project-dir", str(kb_project), "--format", "html"],
    )
    assert res_doxtr_build.exit_code == 0, res_doxtr_build.output
    assert (kb_project / "build" / "slices" / "primer" / "html" / "index.html").is_file()
