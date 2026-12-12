"""Cross-reference policy handler for excluded/pruned targets during sliced builds."""

from __future__ import annotations

import posixpath
import re
from typing import TYPE_CHECKING, Any

from docutils import nodes
from sphinx.util import logging

from doxtr_slice.models import UnresolvedLinkPolicy, UnresolvedRefRecord
from doxtr_slice.scanner import slugify
from doxtr_slice.sphinx_ext.state import SliceBuildState

if TYPE_CHECKING:
    from sphinx.application import Sphinx
    from sphinx.environment import BuildEnvironment

logger = logging.getLogger(__name__)

_XLINK_PLACEHOLDER_RE = re.compile(r"^\|xlink-(?:ref|term)-(.+?)(-full)?\|$")
_HANDLED_REFTYPES = frozenset({"ref", "doc", "numref", "term", "any"})


def _normalize_doc_ref(reftarget: str, refdoc: str) -> str:
    clean = reftarget.strip()
    if clean.startswith("/"):
        norm = clean.lstrip("/")
    elif refdoc and "/" in refdoc:
        norm = posixpath.normpath(posixpath.join(posixpath.dirname(refdoc), clean))
    else:
        norm = posixpath.normpath(clean)
    for ext in (".rst", ".md"):
        if norm.endswith(ext):
            norm = norm[: -len(ext)]
            break
    return norm


def _lookup_excluded_target(
    state: SliceBuildState,
    reftype: str,
    reftarget: str,
    refdoc: str,
) -> tuple[str, str, str] | None:
    """Resolve *reftarget* against runtime catalog and full KB index."""
    if reftype == "doc":
        doc_key = _normalize_doc_ref(reftarget, refdoc)
        doc_node = state.kb_index.docs.get(doc_key)
        if doc_node is not None:
            return doc_key, "", doc_node.title
        return None

    # Prefer runtime catalog captured before doctree pruning.
    for candidate in (reftarget, slugify(reftarget)):
        if candidate and candidate in state.runtime_catalog:
            return state.runtime_catalog[candidate]

    if reftarget in state.kb_index.label_map:
        return state.kb_index.label_map[reftarget]

    slug_key = slugify(reftarget)
    for candidate in (reftarget, slug_key):
        if candidate and candidate in state.kb_index.slug_map:
            return state.kb_index.slug_map[candidate][0]

    # Fallback: :any: might target a document name too.
    if reftype == "any":
        doc_key = _normalize_doc_ref(reftarget, refdoc)
        doc_node = state.kb_index.docs.get(doc_key)
        if doc_node is not None:
            return doc_key, "", doc_node.title

    return None


def _humanize_fallback(reftarget: str) -> str:
    cleaned = reftarget.strip().strip("|")
    for prefix in ("xlink-ref-", "xlink-term-"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    if cleaned.endswith("-full"):
        cleaned = cleaned[:-5]
    return cleaned.replace("-", " ").replace("_", " ").strip().title() or reftarget


def _extract_placeholder_kind(contnode: nodes.Element) -> bool:
    classes = set(contnode.get("classes", []))
    if "xlink-ref-placeholder" in classes or "xlink-term-placeholder" in classes:
        return True
    return bool(_XLINK_PLACEHOLDER_RE.match(contnode.astext().strip()))


def handle_missing_reference(
    app: Sphinx,
    env: BuildEnvironment,
    node: nodes.Element,
    contnode: nodes.Element,
) -> nodes.Node | None:
    """Resolve references pointing to excluded KB docs/sections per ``[links].unresolved``."""
    state: SliceBuildState | None = getattr(app, "_doxtr_slice_state", None)
    if state is None:
        return None

    reftype = str(node.get("reftype", "") or "")
    reftarget = str(node.get("reftarget", "") or "")
    refdoc = str(node.get("refdoc", "") or getattr(env.current_document, "docname", "") or "")
    refexplicit = bool(node.get("refexplicit", False))
    is_xlink_placeholder = _extract_placeholder_kind(contnode)
    from_pruned_doc = bool(node.get("slice_pruned_doc"))

    hit = _lookup_excluded_target(state, reftype, reftarget, refdoc)
    should_handle = (
        hit is not None or from_pruned_doc or is_xlink_placeholder or reftype in _HANDLED_REFTYPES
    )
    if not should_handle:
        return None

    target_doc = hit[0] if hit else ""
    target_anchor = hit[1] if hit else ""
    target_title = hit[2] if hit else ""

    raw_cont = contnode.astext().strip()
    if (
        reftype == "numref"
        and raw_cont
        and ("%s" in raw_cont or "{name}" in raw_cont or "{number}" in raw_cont)
    ):
        title_or_fallback = target_title or _humanize_fallback(reftarget)
        display_text = (
            raw_cont.replace("{name}", title_or_fallback)
            .replace("{number}", "")
            .replace("%s", title_or_fallback)
            .strip()
        )
    elif refexplicit and raw_cont and not is_xlink_placeholder:
        display_text = raw_cont
    elif target_title:
        display_text = target_title
    elif raw_cont and not is_xlink_placeholder:
        display_text = raw_cont
    else:
        display_text = _humanize_fallback(reftarget)

    policy = state.config.links.unresolved
    suffix = state.config.links.plain_suffix
    source_line: int | None = node.line if isinstance(getattr(node, "line", None), int) else None

    if policy == UnresolvedLinkPolicy.EXTERNAL:
        base_url = state.config.links.base_url.rstrip("/")
        if base_url and target_doc:
            frag = f"#{target_anchor}" if target_anchor else ""
            url = f"{base_url}/{target_doc}.html{frag}"
            state.unresolved_refs.append(
                UnresolvedRefRecord(
                    source_doc=refdoc,
                    source_line=source_line,
                    reftype=reftype,
                    reftarget=reftarget,
                    target_doc=target_doc,
                    target_title=target_title or display_text,
                    action="external",
                    resolved_value=url,
                )
            )
            ref_node = nodes.reference(
                "", "", internal=False, refuri=url, classes=["doxtr-slice-external"]
            )
            ref_node += nodes.inline("", display_text)
            return ref_node
        # Fall back to warn+plain if target_doc could not be mapped to a URL.
        logger.warning(
            "[doxtr-slice] Could not map unresolved %s:%r in %s to an external URL; rendering plain text.",
            reftype,
            reftarget,
            refdoc,
            location=node,
            type="slice",
            subtype="unresolved_ref",
        )
        state.unresolved_refs.append(
            UnresolvedRefRecord(
                source_doc=refdoc,
                source_line=source_line,
                reftype=reftype,
                reftarget=reftarget,
                target_doc=target_doc,
                target_title=target_title or display_text,
                action="plain",
                resolved_value=f"{display_text}{suffix}",
            )
        )
        return nodes.inline("", f"{display_text}{suffix}", classes=["doxtr-slice-unresolved"])

    if policy in (UnresolvedLinkPolicy.WARN, UnresolvedLinkPolicy.AUTO_INCLUDE):
        logger.warning(
            "[doxtr-slice] Unresolved %s target %r in %s (target doc: %s) rendered as plain text.",
            reftype,
            reftarget,
            refdoc,
            target_doc or "unknown",
            location=node,
            type="slice",
            subtype="unresolved_ref",
        )
        state.unresolved_refs.append(
            UnresolvedRefRecord(
                source_doc=refdoc,
                source_line=source_line,
                reftype=reftype,
                reftarget=reftarget,
                target_doc=target_doc,
                target_title=target_title or display_text,
                action="warn",
                resolved_value=f"{display_text}{suffix}",
            )
        )
        return nodes.inline("", f"{display_text}{suffix}", classes=["doxtr-slice-unresolved"])

    if policy == UnresolvedLinkPolicy.ERROR:
        state.unresolved_refs.append(
            UnresolvedRefRecord(
                source_doc=refdoc,
                source_line=source_line,
                reftype=reftype,
                reftarget=reftarget,
                target_doc=target_doc,
                target_title=target_title or display_text,
                action="error",
                resolved_value=display_text,
            )
        )
        return nodes.inline("", display_text, classes=["doxtr-slice-unresolved"])

    # Default: UnresolvedLinkPolicy.PLAIN
    state.unresolved_refs.append(
        UnresolvedRefRecord(
            source_doc=refdoc,
            source_line=source_line,
            reftype=reftype,
            reftarget=reftarget,
            target_doc=target_doc,
            target_title=target_title or display_text,
            action="plain",
            resolved_value=f"{display_text}{suffix}",
        )
    )
    return nodes.inline("", f"{display_text}{suffix}", classes=["doxtr-slice-unresolved"])


def resolve_slice_state_from_env(env: Any) -> SliceBuildState | None:
    """Safely look up SliceBuildState attached to *env*."""
    val = getattr(env, "_doxtr_slice_state", None)
    return val if isinstance(val, SliceBuildState) else None
