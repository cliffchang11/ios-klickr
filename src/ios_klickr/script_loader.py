"""Klick'r (Smart-AutoClicker) version 21 zip/json loader, scaler, and exporter."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Optional
import zipfile

import cv2
import numpy as np

from .models import (
    Action,
    Condition,
    ConditionOperator,
    DetectionType,
    Event,
    EventToggle,
    Rect,
    Scenario,
)


def _scale_coord(value: int, scale: float, max_bound: int) -> int:
    return max(0, min(max_bound, int(round(value * scale))))


def _scale_rect(rect: Rect, scale_x: float, scale_y: float, max_w: int, max_h: int) -> Rect:
    left = _scale_coord(rect.left, scale_x, max_w)
    top = _scale_coord(rect.top, scale_y, max_h)
    right = _scale_coord(rect.right, scale_x, max_w)
    bottom = _scale_coord(rect.bottom, scale_y, max_h)
    return Rect(
        left=left,
        top=top,
        right=max(left + 1, right) if max_w > 0 else right,
        bottom=max(top + 1, bottom) if max_h > 0 else bottom,
    )


def _resize_png_bytes(png_bytes: bytes, target_w: int, target_h: int) -> bytes:
    if target_w <= 0 or target_h <= 0:
        return png_bytes
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None:
        return png_bytes
    src_h, src_w = img.shape[:2]
    if src_w == target_w and src_h == target_h:
        return png_bytes
    interp = cv2.INTER_AREA if (target_w < src_w or target_h < src_h) else cv2.INTER_CUBIC
    resized = cv2.resize(img, (target_w, target_h), interpolation=interp)
    ok, buf = cv2.imencode(".png", resized)
    return buf.tobytes() if ok else png_bytes


def load_klickr_zip(
    zip_path: str | Path,
    target_screen_size: Optional[tuple[int, int]] = None,
) -> Scenario:
    """Load a Klick'r .zip archive and optionally adapt coordinates/images to target_screen_size."""
    zip_path = Path(zip_path)
    with zipfile.ZipFile(zip_path, "r") as zf:
        json_member = _find_scenario_json(zf)
        prefix = str(Path(json_member).parent)
        prefix = "" if prefix == "." else f"{prefix}/"
        raw = json.loads(zf.read(json_member).decode("utf-8"))

        src_w = int(raw.get("screenWidth") or 1080)
        src_h = int(raw.get("screenHeight") or 1920)
        sc_wrapper = raw["scenario"]
        sc_meta = sc_wrapper["scenario"]

        if target_screen_size and target_screen_size[0] > 0 and target_screen_size[1] > 0:
            dst_w, dst_h = target_screen_size
        else:
            dst_w, dst_h = src_w, src_h

        scale_x = dst_w / src_w
        scale_y = dst_h / src_h
        needs_scale = (dst_w != src_w) or (dst_h != src_h)

        events: list[Event] = []
        for ev_entry in sc_wrapper.get("events", []):
            events.append(
                _parse_event(
                    ev_entry,
                    zf=zf,
                    prefix=prefix,
                    needs_scale=needs_scale,
                    scale_x=scale_x,
                    scale_y=scale_y,
                    dst_w=dst_w,
                    dst_h=dst_h,
                )
            )

        events.sort(key=lambda e: e.priority)
        return Scenario(
            id=int(sc_meta.get("id", 1)),
            name=str(sc_meta.get("name", "Scenario")),
            version=int(raw.get("version", 21)),
            screen_width=dst_w,
            screen_height=dst_h,
            detection_quality=int(sc_meta.get("detectionQuality", 1000)),
            events=events,
            source_screen_width=src_w,
            source_screen_height=src_h,
        )


def _find_scenario_json(zf: zipfile.ZipFile) -> str:
    json_files = [n for n in zf.namelist() if n.endswith(".json") and not n.startswith("__MACOSX")]
    if not json_files:
        raise ValueError("No scenario .json file found inside zip archive")
    # Prefer top-most or shortest path json
    json_files.sort(key=len)
    return json_files[0]


def _parse_event(
    ev_entry: dict,
    *,
    zf: zipfile.ZipFile,
    prefix: str,
    needs_scale: bool,
    scale_x: float,
    scale_y: float,
    dst_w: int,
    dst_h: int,
) -> Event:
    ev_meta = ev_entry["event"]
    conditions = [
        _parse_condition(
            c,
            zf=zf,
            prefix=prefix,
            needs_scale=needs_scale,
            scale_x=scale_x,
            scale_y=scale_y,
            dst_w=dst_w,
            dst_h=dst_h,
        )
        for c in ev_entry.get("conditions", [])
    ]
    actions = [
        _parse_action(
            a,
            needs_scale=needs_scale,
            scale_x=scale_x,
            scale_y=scale_y,
            dst_w=dst_w,
            dst_h=dst_h,
        )
        for a in ev_entry.get("actions", [])
    ]
    return Event(
        id=int(ev_meta["id"]),
        scenario_id=int(ev_meta.get("scenarioId", 1)),
        name=str(ev_meta.get("name", "Event")),
        priority=int(ev_meta.get("priority", 0)),
        condition_operator=ConditionOperator(int(ev_meta.get("conditionOperator", 1))),
        enabled_on_start=bool(ev_meta.get("enabledOnStart", True)),
        keep_detecting=bool(ev_meta.get("keepDetecting", False)),
        detection_cooldown_ms=int(ev_meta.get("detectionCooldownMs", 0)),
        type=str(ev_meta.get("type", "IMAGE_EVENT")),
        conditions=conditions,
        actions=actions,
    )


def _parse_condition(
    c: dict,
    *,
    zf: zipfile.ZipFile,
    prefix: str,
    needs_scale: bool,
    scale_x: float,
    scale_y: float,
    dst_w: int,
    dst_h: int,
) -> Condition:
    area = Rect(
        left=int(c["areaLeft"]),
        top=int(c["areaTop"]),
        right=int(c["areaRight"]),
        bottom=int(c["areaBottom"]),
    )
    det_area: Optional[Rect] = None
    if "detectionAreaLeft" in c:
        det_area = Rect(
            left=int(c["detectionAreaLeft"]),
            top=int(c["detectionAreaTop"]),
            right=int(c["detectionAreaRight"]),
            bottom=int(c["detectionAreaBottom"]),
        )

    path = str(c["path"])
    img_bytes: Optional[bytes] = None
    candidate = f"{prefix}{path}" if not path.startswith(prefix) else path
    if candidate in zf.namelist():
        img_bytes = zf.read(candidate)
    elif path in zf.namelist():
        img_bytes = zf.read(path)

    if needs_scale:
        area = _scale_rect(area, scale_x, scale_y, dst_w, dst_h)
        if det_area is not None:
            det_area = _scale_rect(det_area, scale_x, scale_y, dst_w, dst_h)
        if img_bytes is not None:
            img_bytes = _resize_png_bytes(img_bytes, area.width, area.height)

    return Condition(
        id=int(c["id"]),
        event_id=int(c["eventId"]),
        name=str(c.get("name", "Condition")),
        path=path,
        area=area,
        threshold=int(c.get("threshold", 10)),
        detection_type=DetectionType(int(c.get("detectionType", 1))),
        should_be_detected=bool(c.get("shouldBeDetected", True)),
        priority=int(c.get("priority", 0)),
        detection_area=det_area,
        image_bytes=img_bytes,
        type=str(c.get("type", "ON_IMAGE_DETECTED")),
    )


def _parse_action(
    a_entry: dict,
    *,
    needs_scale: bool,
    scale_x: float,
    scale_y: float,
    dst_w: int,
    dst_h: int,
) -> Action:
    a = a_entry["action"]
    toggles = [
        EventToggle(
            target_event_id=int(t["eventId"]),
            toggle_type=str(t["toggleType"]),
        )
        for t in a_entry.get("eventsToggle", [])
        if "eventId" in t and "toggleType" in t
    ]

    x = a.get("x")
    y = a.get("y")
    from_x = a.get("fromX")
    from_y = a.get("fromY")
    to_x = a.get("toX")
    to_y = a.get("toY")

    if needs_scale:
        if x is not None and y is not None:
            x = _scale_coord(int(x), scale_x, dst_w)
            y = _scale_coord(int(y), scale_y, dst_h)
        if None not in (from_x, from_y, to_x, to_y):
            from_x = _scale_coord(int(from_x), scale_x, dst_w)
            from_y = _scale_coord(int(from_y), scale_y, dst_h)
            to_x = _scale_coord(int(to_x), scale_x, dst_w)
            to_y = _scale_coord(int(to_y), scale_y, dst_h)

    return Action(
        id=int(a["id"]),
        event_id=int(a["eventId"]),
        name=str(a.get("name", "Action")),
        type=str(a["type"]),
        click_position_type=a.get("clickPositionType"),
        click_on_condition_id=a.get("clickOnConditionId"),
        x=int(x) if x is not None else None,
        y=int(y) if y is not None else None,
        press_duration=int(a.get("pressDuration", 100)),
        from_x=int(from_x) if from_x is not None else None,
        from_y=int(from_y) if from_y is not None else None,
        to_x=int(to_x) if to_x is not None else None,
        to_y=int(to_y) if to_y is not None else None,
        swipe_duration=int(a.get("swipeDuration", 300)),
        pause_duration=int(a.get("pauseDuration", 100)),
        events_toggle=toggles,
    )


def export_klickr_zip(scenario: Scenario, out_zip_path: str | Path) -> Path:
    """Export a Scenario back to Klick'r version 21 .zip format."""
    out_zip_path = Path(out_zip_path)
    folder = str(scenario.id)
    events_payload = []

    for ev in scenario.events:
        conds_payload = []
        for c in ev.conditions:
            c_dict = {
                "id": c.id,
                "eventId": c.event_id,
                "name": c.name,
                "type": c.type,
                "priority": c.priority,
                "shouldBeDetected": c.should_be_detected,
                "path": c.path,
                "areaLeft": c.area.left,
                "areaTop": c.area.top,
                "areaRight": c.area.right,
                "areaBottom": c.area.bottom,
                "threshold": c.threshold,
                "detectionType": int(c.detection_type),
            }
            if c.detection_area is not None:
                c_dict.update(
                    {
                        "detectionAreaLeft": c.detection_area.left,
                        "detectionAreaTop": c.detection_area.top,
                        "detectionAreaRight": c.detection_area.right,
                        "detectionAreaBottom": c.detection_area.bottom,
                    }
                )
            conds_payload.append(c_dict)

        acts_payload = []
        for a in ev.actions:
            a_dict: dict = {
                "id": a.id,
                "eventId": a.event_id,
                "name": a.name,
                "type": a.type,
            }
            if a.type == "CLICK":
                a_dict["clickPositionType"] = a.click_position_type or "USER_SELECTED"
                a_dict["pressDuration"] = a.press_duration
                if a.click_on_condition_id is not None:
                    a_dict["clickOnConditionId"] = a.click_on_condition_id
                if a.x is not None and a.y is not None:
                    a_dict["x"] = a.x
                    a_dict["y"] = a.y
            elif a.type == "SWIPE":
                a_dict.update(
                    {
                        "fromX": a.from_x,
                        "fromY": a.from_y,
                        "toX": a.to_x,
                        "toY": a.to_y,
                        "swipeDuration": a.swipe_duration,
                    }
                )
            elif a.type == "PAUSE":
                a_dict["pauseDuration"] = a.pause_duration

            acts_payload.append(
                {
                    "action": a_dict,
                    "intentExtras": [],
                    "eventsToggle": [
                        {"eventId": t.target_event_id, "toggleType": t.toggle_type}
                        for t in a.events_toggle
                    ],
                }
            )

        events_payload.append(
            {
                "event": {
                    "id": ev.id,
                    "scenarioId": ev.scenario_id,
                    "name": ev.name,
                    "type": ev.type,
                    "priority": ev.priority,
                    "conditionOperator": int(ev.condition_operator),
                    "enabledOnStart": ev.enabled_on_start,
                    "keepDetecting": ev.keep_detecting,
                    "detectionCooldownMs": ev.detection_cooldown_ms,
                },
                "conditions": conds_payload,
                "actions": acts_payload,
            }
        )

    root_payload = {
        "version": scenario.version,
        "screenWidth": scenario.screen_width,
        "screenHeight": scenario.screen_height,
        "scenario": {
            "scenario": {
                "id": scenario.id,
                "name": scenario.name,
                "detectionQuality": scenario.detection_quality,
            },
            "events": events_payload,
            "counters": [],
        },
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr(
            f"{folder}/{scenario.id}.json",
            json.dumps(root_payload, ensure_ascii=False, indent=2),
        )
        written_paths: set[str] = set()
        for ev in scenario.events:
            for c in ev.conditions:
                if c.image_bytes and c.path not in written_paths:
                    zf.writestr(f"{folder}/{c.path}", c.image_bytes)
                    written_paths.add(c.path)

    out_zip_path.write_bytes(buf.getvalue())
    return out_zip_path

