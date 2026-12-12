"""Unit tests for TUI pure state engine and async Textual Pilot UI."""

from __future__ import annotations

import asyncio
from pathlib import Path

from doxtr_slice.cli.tui.app import SliceTuiApp
from doxtr_slice.cli.tui.state import CheckState, TuiSliceState
from doxtr_slice.config import load_slice_config
from doxtr_slice.models import StructureMode
from doxtr_slice.scanner import scan_kb


def test_tui_state_tristate_intro_reorder_group_save(kb_project: Path, tmp_path: Path) -> None:
    index = scan_kb(kb_project / "source")
    state = TuiSliceState.from_index(index, project_root=kb_project)

    assert not state.has_selection()
    assert state.node_check_state("networking/intro-networking") == CheckState.UNCHECKED

    # Select whole doc then uncheck one section -> becomes PARTIAL!
    st = state.toggle_node("networking/intro-networking")
    assert st == CheckState.CHECKED
    assert (
        state.node_check_state(
            "networking/intro-networking", "introduction-to-networking/transport-layer/tcp"
        )
        == CheckState.CHECKED
    )

    state.toggle_node("networking/intro-networking", "introduction-to-networking/osi-model")
    assert state.node_check_state("networking/intro-networking") == CheckState.PARTIAL
    assert (
        state.node_check_state(
            "networking/intro-networking", "introduction-to-networking/osi-model"
        )
        == CheckState.UNCHECKED
    )

    # Toggle second doc & reorder outline
    state.toggle_node("software-dev/intro-programming")
    assert [item.docname for item in state.outline] == [
        "networking/intro-networking",
        "software-dev/intro-programming",
    ]
    state.move_outline_item(1, -1)
    assert [item.docname for item in state.outline] == [
        "software-dev/intro-programming",
        "networking/intro-networking",
    ]

    # Toggle intro and assign virtual group
    new_intro = state.toggle_intro("networking/intro-networking")
    assert new_intro is False
    state.add_group("net", "Networking", "Custom net group.")
    state.assign_outline_group(1, "net")

    # Audit detects unresolved refs and add_unresolved_target adds missing doc
    audit = state.compute_audit()
    assert audit is not None and audit.unresolved_refs
    bgp_ref = next(
        (r for r in audit.unresolved_refs if r.target_doc == "networking/routing/bgp"), None
    )
    assert bgp_ref is not None
    assert state.add_unresolved_target(bgp_ref) is True

    # Save & reload round-trip
    out_toml = tmp_path / "saved.toml"
    state.save(out_toml)
    reloaded = load_slice_config(out_toml)
    assert reloaded.slice.structure == StructureMode.CUSTOM
    assert len(reloaded.groups) == 1
    assert reloaded.groups[0].id == "net"


def test_textual_tui_pilot_workflow(kb_project: Path, tmp_path: Path) -> None:
    async def _run() -> None:
        index = scan_kb(kb_project / "source")
        save_target = tmp_path / "pilot.toml"
        state = TuiSliceState.from_index(index, project_root=kb_project, save_path=save_target)
        app = SliceTuiApp(state)

        async with app.run_test(size=(110, 36)) as pilot:
            await pilot.pause()
            # Move down into first child doc and select it with Space
            await pilot.press("j")
            await pilot.press("space")
            await pilot.press("i")
            await pilot.press("m")
            await pilot.pause()

            assert state.has_selection()
            dbg = app.get_debug_state()
            assert len(dbg["outline"]) == 1
            assert dbg["structure"] == "preserve"

            # Toggle back to custom, test MetadataModal ('M'), GroupModal ('g'), and SaveModal ('s')
            await pilot.press("m")
            await pilot.press("M")
            await pilot.pause()
            await pilot.click("#meta-apply")
            await pilot.pause()

            await pilot.press("g")
            await pilot.pause()
            app.screen.query_one("#grp-id").value = "grp1"  # type: ignore[attr-defined]
            app.screen.query_one("#grp-title").value = "Group 1"  # type: ignore[attr-defined]
            await pilot.click("#grp-apply")
            await pilot.pause()
            assert any(g.id == "grp1" for g in state.groups)

            # Test SaveModal ('s')
            await pilot.press("s")
            await pilot.pause()
            await pilot.click("#save-confirm")
            await pilot.pause()
            assert save_target.is_file()

            # Test search filter and drop ('d')
            await pilot.press("slash")
            await pilot.pause()
            app.query_one("#search-bar").value = "mpls"  # type: ignore[attr-defined]
            await pilot.pause()
            app.query_one("#search-bar").value = ""  # type: ignore[attr-defined]
            await pilot.press("enter")
            await pilot.pause()

            await pilot.press("d")
            await pilot.pause()
            assert not state.outline

            # Reload saved config into a fresh TuiSliceState via from_index
            reloaded_cfg = load_slice_config(save_target)
            reloaded_state = TuiSliceState.from_index(
                index, project_root=kb_project, config=reloaded_cfg, save_path=save_target
            )
            assert reloaded_state.has_selection()

    asyncio.run(_run())
