"""Pure CRUD and ordering operations for Scenario, Event, Condition, and Action."""

from __future__ import annotations

import copy
from typing import Optional

from ..models import (
    Action,
    Condition,
    ConditionOperator,
    DetectionType,
    Event,
    Rect,
    Scenario,
)


def next_event_id(scenario: Scenario) -> int:
    return max((e.id for e in scenario.events), default=0) + 1


def next_condition_id(scenario: Scenario) -> int:
    ids = [c.id for e in scenario.events for c in e.conditions]
    return max(ids, default=0) + 1


def next_action_id(scenario: Scenario) -> int:
    ids = [a.id for e in scenario.events for a in e.actions]
    return max(ids, default=0) + 1


def reindex_priorities(scenario: Scenario) -> None:
    """Normalize event priorities to 0..N-1 matching current list order."""
    for idx, ev in enumerate(scenario.events):
        ev.priority = idx


def add_event(scenario: Scenario, name: str = "新事件") -> Event:
    """Create and append a new Event to the scenario."""
    ev = Event(
        id=next_event_id(scenario),
        scenario_id=scenario.id,
        name=name,
        priority=len(scenario.events),
        condition_operator=ConditionOperator.AND,
        enabled_on_start=True,
    )
    scenario.events.append(ev)
    reindex_priorities(scenario)
    return ev


def duplicate_event(scenario: Scenario, index: int) -> Optional[Event]:
    """Deep-copy an event with fresh IDs and insert right below the original."""
    if not (0 <= index < len(scenario.events)):
        return None
    src = scenario.events[index]
    new_ev_id = next_event_id(scenario)
    cond_base = next_condition_id(scenario)
    act_base = next_action_id(scenario)

    cond_id_map: dict[int, int] = {}
    new_conds: list[Condition] = []
    for offset, c in enumerate(src.conditions):
        nc = copy.deepcopy(c)
        nc.id = cond_base + offset
        nc.event_id = new_ev_id
        nc.path = f"Condition_{nc.id}.png"
        cond_id_map[c.id] = nc.id
        new_conds.append(nc)

    new_acts: list[Action] = []
    for offset, a in enumerate(src.actions):
        na = copy.deepcopy(a)
        na.id = act_base + offset
        na.event_id = new_ev_id
        if na.click_on_condition_id in cond_id_map:
            na.click_on_condition_id = cond_id_map[na.click_on_condition_id]
        new_acts.append(na)

    cloned = Event(
        id=new_ev_id,
        scenario_id=src.scenario_id,
        name=f"{src.name} (複製)",
        priority=src.priority + 1,
        condition_operator=src.condition_operator,
        enabled_on_start=src.enabled_on_start,
        keep_detecting=src.keep_detecting,
        detection_cooldown_ms=src.detection_cooldown_ms,
        type=src.type,
        conditions=new_conds,
        actions=new_acts,
    )
    scenario.events.insert(index + 1, cloned)
    reindex_priorities(scenario)
    return cloned


def delete_event(scenario: Scenario, index: int) -> bool:
    """Remove event at index and normalize priorities."""
    if not (0 <= index < len(scenario.events)):
        return False
    scenario.events.pop(index)
    reindex_priorities(scenario)
    return True


def move_event(scenario: Scenario, index: int, delta: int) -> Optional[int]:
    """Move event by delta (-1 up, +1 down), returning the new index or None."""
    target = index + delta
    if not (0 <= index < len(scenario.events)) or not (0 <= target < len(scenario.events)):
        return None
    return reorder_event(scenario, index, target)


def reorder_event(scenario: Scenario, src_index: int, dst_index: int) -> Optional[int]:
    """Move event from src_index to dst_index atomically and normalize priorities."""
    n = len(scenario.events)
    if not (0 <= src_index < n) or not (0 <= dst_index < n) or src_index == dst_index:
        return None
    reordered = list(scenario.events)
    ev = reordered.pop(src_index)
    reordered.insert(dst_index, ev)
    for idx, item in enumerate(reordered):
        item.priority = idx
    scenario.events[:] = reordered
    return dst_index


def reorder_events_by_ids(scenario: Scenario, ordered_ids: list[int]) -> bool:
    """Atomically reorder scenario.events according to ordered_ids and normalize priorities."""
    if len(ordered_ids) != len(scenario.events):
        return False
    by_id = {ev.id: ev for ev in scenario.events}
    if set(ordered_ids) != set(by_id.keys()):
        return False
    current_ids = [ev.id for ev in scenario.events]
    if ordered_ids == current_ids:
        return False
    reordered = [by_id[eid] for eid in ordered_ids]
    for idx, item in enumerate(reordered):
        item.priority = idx
    scenario.events[:] = reordered
    return True


def add_condition(
    scenario: Scenario,
    event: Event,
    rect: Rect,
    png_bytes: bytes,
    name: str = "新條件",
    default_search_area: Optional[Rect] = None,
) -> Condition:
    """Create and append a new Condition from a captured screen ROI."""
    cid = next_condition_id(scenario)
    cond = Condition(
        id=cid,
        event_id=event.id,
        name=name,
        path=f"Condition_{cid}.png",
        area=rect,
        threshold=10,
        detection_type=DetectionType.IN_AREA,
        should_be_detected=True,
        priority=len(event.conditions),
        detection_area=copy.deepcopy(default_search_area) if default_search_area else None,
        image_bytes=png_bytes,
    )
    event.conditions.append(cond)
    return cond


def delete_condition(event: Event, index: int) -> bool:
    """Delete condition at index from event."""
    if not (0 <= index < len(event.conditions)):
        return False
    event.conditions.pop(index)
    return True


def add_action(scenario: Scenario, event: Event, action_type: str) -> Action:
    """Create and append a CLICK, SWIPE, or PAUSE action to event."""
    aid = next_action_id(scenario)
    cx, cy = scenario.screen_width // 2, scenario.screen_height // 2
    if action_type == "CLICK":
        click_pos = "ON_DETECTED_CONDITION" if event.conditions else "USER_SELECTED"
        cond_id = event.conditions[0].id if event.conditions else None
        act = Action(
            id=aid,
            event_id=event.id,
            name="點擊",
            type="CLICK",
            click_position_type=click_pos,
            click_on_condition_id=cond_id,
            x=cx,
            y=cy,
            press_duration=100,
        )
    elif action_type == "SWIPE":
        act = Action(
            id=aid,
            event_id=event.id,
            name="滑動",
            type="SWIPE",
            from_x=cx,
            from_y=int(scenario.screen_height * 0.65),
            to_x=cx,
            to_y=int(scenario.screen_height * 0.35),
            swipe_duration=350,
        )
    else:
        act = Action(
            id=aid,
            event_id=event.id,
            name="等待",
            type="PAUSE",
            pause_duration=500,
        )
    event.actions.append(act)
    return act


def delete_action(event: Event, index: int) -> bool:
    """Delete action at index from event."""
    if not (0 <= index < len(event.actions)):
        return False
    event.actions.pop(index)
    return True


def move_action(event: Event, index: int, delta: int) -> Optional[int]:
    """Move action within an event by delta (-1 up, +1 down)."""
    target = index + delta
    if not (0 <= index < len(event.actions)) or not (0 <= target < len(event.actions)):
        return None
    event.actions[index], event.actions[target] = (
        event.actions[target],
        event.actions[index],
    )
    return target

