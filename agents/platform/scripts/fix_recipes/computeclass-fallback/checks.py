"""Safety checks for the `computeclass-fallback` recipe. Stdlib only."""

from __future__ import annotations

from typing import Any

READ_KINDS = "computeclasses.cloud.google.com"
read_kinds = READ_KINDS
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
NAME_AVAILABLE = "name-available"
CHECK_NAMES = (NAME_AVAILABLE,)


def _result(name: str, passed: bool, detail: str, status: str | None = None) -> dict[str, Any]:
    return {"name": name, "passed": passed, "detail": detail, "status": status or (PASS if passed else FAIL)}


def unanswered(detail: str) -> list[dict[str, Any]]:
    return [_result(name, False, detail, UNKNOWN) for name in CHECK_NAMES]


def checks(change: Any, live: dict[str, Any]) -> list[dict[str, Any]]:
    """Ensure the proposed ComputeClass name does not collide with an existing one."""
    target_name = str(getattr(change, "name", "") or "")
    if not target_name:
        return unanswered("no compute class name supplied")
    items = [i for i in live.get("items") or [] if isinstance(i, dict)]
    existing = {str((i.get("metadata") or {}).get("name") or "") for i in items}
    collision = target_name in existing
    return [
        _result(
            NAME_AVAILABLE,
            not collision,
            f"ComputeClass {target_name} already exists" if collision else f"ComputeClass {target_name} is available",
        )
    ]
