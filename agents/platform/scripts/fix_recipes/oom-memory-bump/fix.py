"""The `oom-memory-bump` edit guard: bounded memory-limit increases only.

Requires exact integer Kubernetes quantity syntax, ``old < new <= 2 * old``,
and ``new <= MAX_MEMORY_LIMIT_BYTES`` (16 Gi). Stdlib only.
"""

from __future__ import annotations

import re
from typing import Any

MEMORY_LIMIT_PATH = ("spec", "template", "spec", "containers", 0, "resources", "limits", "memory")
MAX_MULTIPLIER = 2
MAX_MEMORY_LIMIT_BYTES = 16 * 1024 * 1024 * 1024
QUANTITY_RE = re.compile(r"^([1-9][0-9]*)(Ki|Mi|Gi|Ti|K|M|G|T)?$")
UNIT_BYTES = {
    "": 1,
    "Ki": 1024,
    "Mi": 1024**2,
    "Gi": 1024**3,
    "Ti": 1024**4,
    "K": 1000,
    "M": 1000**2,
    "G": 1000**3,
    "T": 1000**4,
}


def parse_memory_bytes(raw: Any) -> int | None:
    """Parse an integer Kubernetes memory quantity into bytes, or None."""
    if not isinstance(raw, str):
        return None
    match = QUANTITY_RE.fullmatch(raw)
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2) or ""
    return amount * UNIT_BYTES[unit]


def allowed_edit(path: tuple[str | int, ...], old: Any, new: Any) -> bool:
    """Return True only when ``new`` is a bounded increase (up to 2x, <= 16 Gi)."""
    if path != MEMORY_LIMIT_PATH:
        return False
    old_bytes = parse_memory_bytes(old)
    new_bytes = parse_memory_bytes(new)
    if old_bytes is None or new_bytes is None:
        return False
    return old_bytes < new_bytes <= old_bytes * MAX_MULTIPLIER and new_bytes <= MAX_MEMORY_LIMIT_BYTES
