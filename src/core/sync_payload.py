"""Wire-level commands shared by the desktop send paths."""
from enum import Enum


class WhiteMode(Enum):
    DAYLIGHT = 6500


SyncPayload = tuple[int, ...] | WhiteMode
