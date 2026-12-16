"""Data models matching Klick'r (Smart-AutoClicker) version 21 schema."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Optional


class DetectionType(IntEnum):
    """Condition image detection scope modes in Klick'r."""

    EXACT = 1
    WHOLE_SCREEN = 2
    IN_AREA = 3


class ConditionOperator(IntEnum):
    """Logical operator combining multiple conditions in an event."""

    AND = 1
    OR = 2


@dataclass
class Rect:
    """Pixel-space rectangle."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center(self) -> tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)


@dataclass
class Condition:
    """An image-matching condition belonging to an Event."""

    id: int
    event_id: int
    name: str
    path: str
    area: Rect
    threshold: int = 10
    detection_type: DetectionType = DetectionType.EXACT
    should_be_detected: bool = True
    priority: int = 0
    detection_area: Optional[Rect] = None
    image_bytes: Optional[bytes] = None
    type: str = "ON_IMAGE_DETECTED"


@dataclass
class EventToggle:
    """Action side-effect that enables/disables/toggles another event."""

    target_event_id: int
    toggle_type: str  # ENABLE, DISABLE, TOGGLE


@dataclass
class Action:
    """An executable action (CLICK, SWIPE, PAUSE) triggered when an event fires."""

    id: int
    event_id: int
    name: str
    type: str  # CLICK, SWIPE, PAUSE
    # CLICK fields
    click_position_type: Optional[str] = None  # USER_SELECTED, ON_DETECTED_CONDITION
    click_on_condition_id: Optional[int] = None
    x: Optional[int] = None
    y: Optional[int] = None
    press_duration: int = 100
    # SWIPE fields
    from_x: Optional[int] = None
    from_y: Optional[int] = None
    to_x: Optional[int] = None
    to_y: Optional[int] = None
    swipe_duration: int = 300
    # PAUSE fields
    pause_duration: int = 100
    # Event toggles
    events_toggle: list[EventToggle] = field(default_factory=list)


@dataclass
class Event:
    """A Klick'r automation event with conditions and actions."""

    id: int
    scenario_id: int
    name: str
    priority: int
    condition_operator: ConditionOperator = ConditionOperator.AND
    enabled_on_start: bool = True
    keep_detecting: bool = False
    detection_cooldown_ms: int = 0
    type: str = "IMAGE_EVENT"
    conditions: list[Condition] = field(default_factory=list)
    actions: list[Action] = field(default_factory=list)


@dataclass
class Scenario:
    """A complete Klick'r scenario including screen metadata and events."""

    id: int
    name: str
    version: int
    screen_width: int
    screen_height: int
    detection_quality: int = 1000
    events: list[Event] = field(default_factory=list)
    source_screen_width: Optional[int] = None
    source_screen_height: Optional[int] = None

