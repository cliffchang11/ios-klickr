"""Tests for scenario_ops CRUD/reordering and GUI full event/condition/action editing."""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ios_klickr.gui import scenario_ops
from ios_klickr.gui.main_window import MainWindow
from ios_klickr.models import ConditionOperator, Rect, Scenario


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_scenario_ops_event_condition_action_crud() -> None:
    sc = Scenario(id=1, name="S", version=21, screen_width=1290, screen_height=2796)
    e1 = scenario_ops.add_event(sc, "E1")
    e2 = scenario_ops.add_event(sc, "E2")
    assert [e.priority for e in sc.events] == [0, 1]

    # Move E2 up -> E2 becomes priority 0
    new_idx = scenario_ops.move_event(sc, 1, -1)
    assert new_idx == 0
    assert [e.name for e in sc.events] == ["E2", "E1"]
    assert [e.priority for e in sc.events] == [0, 1]

    # Add condition & action to E2, then duplicate
    c1 = scenario_ops.add_condition(sc, e2, Rect(10, 10, 50, 50), b"png")
    a1 = scenario_ops.add_action(sc, e2, "CLICK")
    assert a1.click_on_condition_id == c1.id

    cloned = scenario_ops.duplicate_event(sc, 0)
    assert cloned is not None
    assert cloned.id != e2.id
    assert cloned.conditions[0].id != c1.id
    assert cloned.actions[0].click_on_condition_id == cloned.conditions[0].id
    assert [e.priority for e in sc.events] == [0, 1, 2]

    # Delete cloned event
    assert scenario_ops.delete_event(sc, 1) is True
    assert len(sc.events) == 2

    # Action add/move/delete
    scenario_ops.add_action(sc, e1, "SWIPE")
    scenario_ops.add_action(sc, e1, "PAUSE")
    assert [a.type for a in e1.actions] == ["SWIPE", "PAUSE"]
    assert scenario_ops.move_action(e1, 1, -1) == 0
    assert [a.type for a in e1.actions] == ["PAUSE", "SWIPE"]
    assert scenario_ops.delete_action(e1, 0) is True
    assert [a.type for a in e1.actions] == ["SWIPE"]


def test_main_window_full_editing_flow() -> None:
    _get_app()
    win = MainWindow()
    win._scenario = Scenario(id=1, name="EditTest", version=21, screen_width=1290, screen_height=2796)
    win._populate_events()

    # Add event, toggle ignore, edit name/operator/cooldown
    win._on_ev_add()
    assert win.event_list.count() == 1
    win._on_ev_toggle()
    assert win._current_event().enabled_on_start is False
    win.ev_name_edit.setText("自動攻擊")
    win.ev_op_combo.setCurrentIndex(1)  # OR
    win.ev_cooldown_spin.setValue(500)
    win.ev_keep_chk.setChecked(True)
    win._on_ev_props_changed()
    ev = win._current_event()
    assert ev.name == "自動攻擊"
    assert ev.condition_operator == ConditionOperator.OR
    assert ev.detection_cooldown_ms == 500
    assert ev.keep_detecting is True

    # Add first condition -> defaults to 10%, IN_AREA, and [368, 1061, 992, 1743]
    win._on_cond_add_clicked()
    win._on_roi_captured(Rect(50, 60, 120, 140), b"fake-png")
    assert len(ev.conditions) == 1
    assert ev.conditions[0].threshold == 10
    assert ev.conditions[0].detection_type.name == "IN_AREA"
    assert ev.conditions[0].detection_area == Rect(368, 1061, 992, 1743)

    # Pick search area on first condition -> remembered for subsequent conditions
    win._on_search_area_clicked()
    win._on_roi_captured(Rect(100, 200, 900, 1800), b"")
    assert ev.conditions[0].detection_area == Rect(100, 200, 900, 1800)

    # Add second condition -> automatically inherits remembered search area
    win._on_cond_add_clicked()
    win._on_roi_captured(Rect(10, 20, 40, 50), b"fake-png-2")
    assert len(ev.conditions) == 2
    assert ev.conditions[1].detection_area == Rect(100, 200, 900, 1800)

    # Switch second condition back to WHOLE and click Apply Default Area
    win.det_type_combo.setCurrentIndex(1)
    assert ev.conditions[1].detection_type.name == "WHOLE_SCREEN"
    win._on_apply_default_area_clicked()
    assert ev.conditions[1].detection_type.name == "IN_AREA"
    assert ev.conditions[1].detection_area == Rect(100, 200, 900, 1800)

    win.cond_should_combo.setCurrentIndex(1)  # shouldBeDetected=False
    win._on_cond_props_changed()
    assert ev.conditions[1].should_be_detected is False

    # Add SWIPE action and set path via swipe callback
    win._on_act_add("SWIPE")
    assert len(ev.actions) == 1
    win._on_pick_swipe_clicked()
    win._on_swipe_captured(100, 1500, 100, 500)
    assert (ev.actions[0].from_x, ev.actions[0].to_y) == (100, 500)

    win.close()


def test_main_window_autosave_on_edit(tmp_path) -> None:
    from ios_klickr.script_loader import export_klickr_zip, load_klickr_zip

    _get_app()
    zip_file = tmp_path / "auto.zip"
    sc = Scenario(id=1, name="Auto", version=21, screen_width=1290, screen_height=2796)
    scenario_ops.add_event(sc, "Orig")
    export_klickr_zip(sc, zip_file)

    win = MainWindow()
    win._load_scenario_file(str(zip_file), auto=False)
    win.ev_name_edit.setText("自動儲存後名稱")
    win._on_ev_props_changed()
    assert win._autosave_timer.isActive() is True
    # Closing flushes pending autosave immediately
    win.close()

    reloaded = load_klickr_zip(zip_file)
    assert reloaded.events[0].name == "自動儲存後名稱"


def test_scenario_ops_drag_reorder_helpers() -> None:
    sc = Scenario(id=1, name="Order", version=21, screen_width=1179, screen_height=2556)
    e0 = scenario_ops.add_event(sc, "A")
    e1 = scenario_ops.add_event(sc, "B")
    e2 = scenario_ops.add_event(sc, "C")
    e3 = scenario_ops.add_event(sc, "D")

    # Drag D (index 3) to top (index 0)
    assert scenario_ops.reorder_event(sc, 3, 0) == 0
    assert [e.name for e in sc.events] == ["D", "A", "B", "C"]
    assert [e.priority for e in sc.events] == [0, 1, 2, 3]

    # Drag A (index 1) to bottom (index 3)
    assert scenario_ops.reorder_event(sc, 1, 3) == 3
    assert [e.name for e in sc.events] == ["D", "B", "C", "A"]
    assert [e.priority for e in sc.events] == [0, 1, 2, 3]

    # No-op / out-of-bounds return None
    assert scenario_ops.reorder_event(sc, 2, 2) is None
    assert scenario_ops.reorder_event(sc, -1, 2) is None
    assert scenario_ops.reorder_event(sc, 0, 99) is None

    # Atomic reorder by IDs
    assert scenario_ops.reorder_events_by_ids(sc, [e2.id, e0.id, e3.id, e1.id]) is True
    assert [e.id for e in sc.events] == [e2.id, e0.id, e3.id, e1.id]
    assert [e.priority for e in sc.events] == [0, 1, 2, 3]
    # Identical order returns False (no unnecessary autosave)
    assert scenario_ops.reorder_events_by_ids(sc, [e2.id, e0.id, e3.id, e1.id]) is False
    # Invalid ID set rejected cleanly
    assert scenario_ops.reorder_events_by_ids(sc, [e2.id, 999999, e3.id, e1.id]) is False


