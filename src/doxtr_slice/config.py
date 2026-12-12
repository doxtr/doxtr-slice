"""TOML configuration loading, validation, serialization, and profile discovery."""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import tomli_w

from doxtr_slice.exceptions import SliceConfigError
from doxtr_slice.models import (
    ExcludeRule,
    GroupSpec,
    IncludeRule,
    LinkPolicyConfig,
    OutputConfig,
    SliceConfig,
    SliceMetadata,
    StructureMode,
    UnresolvedLinkPolicy,
)

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VALID_LATEX_SECTIONING = frozenset({"auto", "part", "chapter", "section"})


def _as_table(raw: Any, section: str) -> Mapping[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise SliceConfigError(f"Configuration section [{section}] must be a TOML table.")
    return raw


def _as_str(table: Mapping[str, Any], key: str, default: str, section: str) -> str:
    val = table.get(key, default)
    if not isinstance(val, str):
        raise SliceConfigError(f"Configuration key '{section}.{key}' must be a string.")
    return val


def _as_bool(table: Mapping[str, Any], key: str, default: bool, section: str) -> bool:
    val = table.get(key, default)
    if not isinstance(val, bool):
        raise SliceConfigError(f"Configuration key '{section}.{key}' must be a boolean.")
    return val


def _as_optional_bool(table: Mapping[str, Any], key: str, section: str) -> bool | None:
    if key not in table:
        return None
    val = table[key]
    if val is None:
        return None
    if not isinstance(val, bool):
        raise SliceConfigError(f"Configuration key '{section}.{key}' must be a boolean.")
    return val


def _as_int(table: Mapping[str, Any], key: str, default: int, section: str) -> int:
    val = table.get(key, default)
    if isinstance(val, bool) or not isinstance(val, int):
        raise SliceConfigError(f"Configuration key '{section}.{key}' must be an integer.")
    return val


def _as_str_tuple(
    table: Mapping[str, Any], key: str, default: tuple[str, ...], section: str
) -> tuple[str, ...]:
    if key not in table:
        return default
    val = table[key]
    if not isinstance(val, list) or not all(isinstance(item, str) for item in val):
        raise SliceConfigError(f"Configuration key '{section}.{key}' must be a list of strings.")
    return tuple(item.strip() for item in val if item.strip())


def _parse_include_rule(raw: Any, section: str) -> IncludeRule:
    tbl = _as_table(raw, section)
    target = _as_str(tbl, "target", "", section).strip()
    if not target:
        raise SliceConfigError(
            f"Configuration entry '{section}.target' must be a non-empty string."
        )
    return IncludeRule(
        target=target,
        sections=_as_str_tuple(tbl, "sections", (), section),
        exclude_sections=_as_str_tuple(tbl, "exclude_sections", (), section),
        include_children=_as_optional_bool(tbl, "include_children", section),
        include_intro=_as_optional_bool(tbl, "include_intro", section),
        title=_as_str(tbl, "title", "", section),
    )


def _parse_exclude_rule(raw: Any, section: str) -> ExcludeRule:
    tbl = _as_table(raw, section)
    target = _as_str(tbl, "target", "", section).strip()
    if not target:
        raise SliceConfigError(
            f"Configuration entry '{section}.target' must be a non-empty string."
        )
    return ExcludeRule(
        target=target,
        sections=_as_str_tuple(tbl, "sections", (), section),
    )


def _parse_group_spec(raw: Any, idx: int) -> GroupSpec:
    section = f"group[{idx}]"
    tbl = _as_table(raw, section)
    group_id = _as_str(tbl, "id", "", section).strip()
    if not group_id or not _SAFE_NAME_RE.fullmatch(group_id):
        raise SliceConfigError(
            f"Configuration key '{section}.id' must match {_SAFE_NAME_RE.pattern!r}."
        )
    title = _as_str(tbl, "title", "", section).strip()
    if not title:
        raise SliceConfigError(f"Configuration key '{section}.title' must be non-empty.")
    preface = _as_str(tbl, "preface", "", section)

    raw_includes = tbl.get("include")
    if raw_includes is None:
        raw_includes = tbl.get("includes")
    if raw_includes is None:
        raw_includes = tbl.get("items")
    if raw_includes is None:
        raw_includes = []
    if not isinstance(raw_includes, list):
        raise SliceConfigError(f"Configuration key '{section}.include' must be a list of tables.")

    parsed_includes = tuple(
        _parse_include_rule(item, f"{section}.include[{sub_idx}]")
        for sub_idx, item in enumerate(raw_includes)
    )
    return GroupSpec(
        id=group_id,
        title=title,
        preface=preface,
        includes=parsed_includes,
    )


def load_slice_config(path: Path) -> SliceConfig:
    """Load and validate a TOML slice configuration from *path*."""
    resolved = path.resolve()
    if not resolved.is_file():
        raise SliceConfigError(f"Slice configuration file not found: {resolved}")

    try:
        with resolved.open("rb") as fh:
            raw = tomllib.load(fh)
    except OSError as exc:
        raise SliceConfigError(f"Unable to read slice config {resolved}: {exc}") from exc
    except Exception as exc:
        raise SliceConfigError(f"Invalid TOML syntax in {resolved}: {exc}") from exc

    if not isinstance(raw, dict):
        raise SliceConfigError(f"Slice config root in {resolved} must be a TOML table.")

    schema_version = raw.get("schema_version", 1)
    if isinstance(schema_version, bool) or schema_version != 1:
        raise SliceConfigError(
            f"Unsupported schema_version {schema_version!r} in {resolved}; expected 1."
        )

    slice_tbl = _as_table(raw.get("slice"), "slice")
    default_name = resolved.stem
    name = _as_str(slice_tbl, "name", default_name, "slice").strip()
    if not name or not _SAFE_NAME_RE.fullmatch(name):
        raise SliceConfigError(
            f"Configuration key 'slice.name' ({name!r}) must match {_SAFE_NAME_RE.pattern!r}."
        )

    raw_structure = _as_str(slice_tbl, "structure", StructureMode.PRESERVE.value, "slice").lower()
    try:
        structure = StructureMode(raw_structure)
    except ValueError as exc:
        valid = ", ".join(m.value for m in StructureMode)
        raise SliceConfigError(
            f"Invalid slice.structure {raw_structure!r}. Expected one of: {valid}."
        ) from exc

    slice_meta = SliceMetadata(
        name=name,
        title=_as_str(slice_tbl, "title", "", "slice"),
        subtitle=_as_str(slice_tbl, "subtitle", "", "slice"),
        author=_as_str(slice_tbl, "author", "", "slice"),
        version=_as_str(slice_tbl, "version", "", "slice"),
        copyright=_as_str(slice_tbl, "copyright", "", "slice"),
        structure=structure,
        include_intro=_as_bool(slice_tbl, "include_intro", True, "slice"),
        preserve_section_nesting=_as_bool(slice_tbl, "preserve_section_nesting", True, "slice"),
        include_ancestor_body=_as_bool(slice_tbl, "include_ancestor_body", True, "slice"),
        replace_root_body=_as_bool(slice_tbl, "replace_root_body", True, "slice"),
        copy_source=_as_bool(slice_tbl, "copy_source", False, "slice"),
        preface=_as_str(slice_tbl, "preface", "", "slice"),
    )

    links_tbl = _as_table(raw.get("links"), "links")
    raw_unresolved = _as_str(
        links_tbl, "unresolved", UnresolvedLinkPolicy.PLAIN.value, "links"
    ).lower()
    try:
        unresolved = UnresolvedLinkPolicy(raw_unresolved)
    except ValueError as exc:
        valid = ", ".join(p.value for p in UnresolvedLinkPolicy)
        raise SliceConfigError(
            f"Invalid links.unresolved {raw_unresolved!r}. Expected one of: {valid}."
        ) from exc

    base_url = _as_str(links_tbl, "base_url", "", "links").strip()
    if unresolved == UnresolvedLinkPolicy.EXTERNAL and not base_url:
        raise SliceConfigError(
            "Configuration key 'links.base_url' must be set when links.unresolved = 'external'."
        )

    auto_depth = _as_int(links_tbl, "auto_include_depth", 1, "links")
    if auto_depth < 0:
        raise SliceConfigError(
            f"Invalid links.auto_include_depth {auto_depth}. Expected integer >= 0."
        )

    links_cfg = LinkPolicyConfig(
        unresolved=unresolved,
        base_url=base_url,
        plain_suffix=_as_str(links_tbl, "plain_suffix", "", "links"),
        auto_include_depth=auto_depth,
        report=_as_bool(links_tbl, "report", True, "links"),
    )

    output_tbl = _as_table(raw.get("output"), "output")
    latex_sec = _as_str(output_tbl, "latex_toplevel_sectioning", "auto", "output").lower()
    if latex_sec not in _VALID_LATEX_SECTIONING:
        valid_sec = ", ".join(sorted(_VALID_LATEX_SECTIONING))
        raise SliceConfigError(
            f"Invalid output.latex_toplevel_sectioning {latex_sec!r}. Expected one of: {valid_sec}."
        )
    latex_name = _as_str(output_tbl, "latex_name", "", "output").strip()
    if latex_name and not _SAFE_NAME_RE.fullmatch(latex_name):
        raise SliceConfigError(
            f"Configuration key 'output.latex_name' ({latex_name!r}) must match {_SAFE_NAME_RE.pattern!r}."
        )

    output_cfg = OutputConfig(
        html_theme=_as_str(output_tbl, "html_theme", "", "output").strip(),
        epub_theme=_as_str(output_tbl, "epub_theme", "", "output").strip(),
        latex_toplevel_sectioning=latex_sec,
        latex_name=latex_name,
    )

    raw_includes = raw.get("include", [])
    if not isinstance(raw_includes, list):
        raise SliceConfigError(
            "Configuration key 'include' must be an array of tables [[include]]."
        )
    includes = tuple(
        _parse_include_rule(item, f"include[{idx}]") for idx, item in enumerate(raw_includes)
    )

    raw_excludes = raw.get("exclude", [])
    if not isinstance(raw_excludes, list):
        raise SliceConfigError(
            "Configuration key 'exclude' must be an array of tables [[exclude]]."
        )
    excludes = tuple(
        _parse_exclude_rule(item, f"exclude[{idx}]") for idx, item in enumerate(raw_excludes)
    )

    raw_groups = raw.get("group", [])
    if not isinstance(raw_groups, list):
        raise SliceConfigError("Configuration key 'group' must be an array of tables [[group]].")
    groups = tuple(_parse_group_spec(item, idx) for idx, item in enumerate(raw_groups))

    seen_group_ids: set[str] = set()
    for group in groups:
        if group.id in seen_group_ids:
            raise SliceConfigError(f"Duplicate [[group]] id {group.id!r} in {resolved}.")
        seen_group_ids.add(group.id)

    has_any_include = bool(includes) or any(bool(g.includes) for g in groups)
    if not has_any_include:
        raise SliceConfigError(
            f"Slice configuration {resolved} must declare at least one [[include]] or [[group.include]] entry."
        )

    return SliceConfig(
        schema_version=1,
        slice=slice_meta,
        links=links_cfg,
        output=output_cfg,
        includes=includes,
        excludes=excludes,
        groups=groups,
        source_path=resolved,
    )


def _serialize_include_rule(rule: IncludeRule) -> dict[str, Any]:
    payload: dict[str, Any] = {"target": rule.target}
    if rule.sections:
        payload["sections"] = list(rule.sections)
    if rule.exclude_sections:
        payload["exclude_sections"] = list(rule.exclude_sections)
    if rule.include_children is not None:
        payload["include_children"] = rule.include_children
    if rule.include_intro is not None:
        payload["include_intro"] = rule.include_intro
    if rule.title:
        payload["title"] = rule.title
    return payload


def _serialize_exclude_rule(rule: ExcludeRule) -> dict[str, Any]:
    payload: dict[str, Any] = {"target": rule.target}
    if rule.sections:
        payload["sections"] = list(rule.sections)
    return payload


def config_to_toml_string(config: SliceConfig) -> str:
    """Render *config* as formatted TOML."""
    slice_dict: dict[str, Any] = {
        "name": config.slice.name,
        "structure": config.slice.structure.value,
        "include_intro": config.slice.include_intro,
        "preserve_section_nesting": config.slice.preserve_section_nesting,
        "include_ancestor_body": config.slice.include_ancestor_body,
        "replace_root_body": config.slice.replace_root_body,
        "copy_source": config.slice.copy_source,
    }
    for optional_key in ("title", "subtitle", "author", "version", "copyright", "preface"):
        val = getattr(config.slice, optional_key)
        if val:
            slice_dict[optional_key] = val

    links_dict: dict[str, Any] = {
        "unresolved": config.links.unresolved.value,
        "auto_include_depth": config.links.auto_include_depth,
        "report": config.links.report,
    }
    if config.links.base_url:
        links_dict["base_url"] = config.links.base_url
    if config.links.plain_suffix:
        links_dict["plain_suffix"] = config.links.plain_suffix

    output_dict: dict[str, Any] = {
        "latex_toplevel_sectioning": config.output.latex_toplevel_sectioning,
    }
    if config.output.html_theme:
        output_dict["html_theme"] = config.output.html_theme
    if config.output.epub_theme:
        output_dict["epub_theme"] = config.output.epub_theme
    if config.output.latex_name:
        output_dict["latex_name"] = config.output.latex_name

    payload: dict[str, Any] = {
        "schema_version": config.schema_version,
        "slice": slice_dict,
        "links": links_dict,
        "output": output_dict,
    }
    if config.includes:
        payload["include"] = [_serialize_include_rule(r) for r in config.includes]
    if config.excludes:
        payload["exclude"] = [_serialize_exclude_rule(r) for r in config.excludes]
    if config.groups:
        groups_list: list[dict[str, Any]] = []
        for grp in config.groups:
            grp_dict: dict[str, Any] = {"id": grp.id, "title": grp.title}
            if grp.preface:
                grp_dict["preface"] = grp.preface
            if grp.includes:
                grp_dict["include"] = [_serialize_include_rule(r) for r in grp.includes]
            groups_list.append(grp_dict)
        payload["group"] = groups_list

    return str(tomli_w.dumps(payload))


def save_slice_config(config: SliceConfig, path: Path) -> Path:
    """Persist *config* to *path* as TOML and return the resolved path."""
    resolved = path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(config_to_toml_string(config), encoding="utf-8")
    return resolved


def discover_slice_config(
    name_or_path: str,
    project_root: Path,
    slices_dir: str = "slices",
) -> Path:
    """Resolve a slice profile name or file path inside *project_root*."""
    raw = name_or_path.strip()
    if not raw:
        raise SliceConfigError("Slice profile name or path must not be empty.")

    candidate = Path(raw)
    searched: list[Path] = []

    if candidate.is_absolute():
        searched.append(candidate)
        if candidate.is_file():
            return candidate.resolve()
    else:
        cwd_cand = (Path.cwd() / candidate).resolve()
        searched.append(cwd_cand)
        if cwd_cand.is_file():
            return cwd_cand

        proj_cand = (project_root / candidate).resolve()
        searched.append(proj_cand)
        if proj_cand.is_file():
            return proj_cand

        stem = raw[:-5] if raw.endswith(".toml") else raw
        for folder in (slices_dir, ".doxtr-slices"):
            named = (project_root / folder / f"{stem}.toml").resolve()
            searched.append(named)
            if named.is_file():
                return named

    tried = ", ".join(str(p) for p in searched)
    raise SliceConfigError(f"Slice configuration '{name_or_path}' not found. Searched: {tried}")


def list_slice_configs(project_root: Path, slices_dir: str = "slices") -> list[Path]:
    """Return sorted ``.toml`` slice profiles in *project_root*/*slices_dir*."""
    target_dir = (project_root / slices_dir).resolve()
    if not target_dir.is_dir():
        return []
    return sorted(p for p in target_dir.iterdir() if p.is_file() and p.suffix == ".toml")
