"""The `computeclass-fallback` fix: additive GKE ComputeClass fallback manifest.

Writes a deterministic ``cloud.google.com/v1`` ``ComputeClass`` ordering a
primary GCE machine family ahead of a fallback machine family with
``whenUnsatisfiable: ScaleUpAnyway``. ``read_inputs`` parses the generated file
back so callers can re-run ``generate`` and verify byte-for-byte equality.
Stdlib only.
"""

from __future__ import annotations

import re

KIND = "computeclass-fallback"
KUBERNETES_NAME_PATTERN = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
FINDING_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,98}[a-z0-9])?$")
CLUSTER_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*$")
ALLOWED_MACHINE_FAMILIES = frozenset({"c3", "c3d", "c4", "e2", "n2", "n2d", "n4", "t2d"})
DEFAULT_PRIMARY_FAMILY = "c4"
DEFAULT_FALLBACK_FAMILY = "n2"
_HEADER_RE = re.compile(
    r"# (?P<cluster>[^\n]*): computeclass-fallback for (?P<name>[^\s()]+) \((?P<finding_id>[^\n()]*)\)\n"
)
_BODY_RE = re.compile(
    r"apiVersion: cloud\.google\.com/v1\n"
    r"kind: ComputeClass\n"
    r"metadata:\n"
    r"  name: (?P<name>[^\n]+)\n"
    r"spec:\n"
    r"  priorities:\n"
    r"  - machineFamily: (?P<primary>[a-z0-9]+)\n"
    r"  - machineFamily: (?P<fallback>[a-z0-9]+)\n"
    r"  whenUnsatisfiable: ScaleUpAnyway\n"
    r"  activeMigration:\n"
    r"    optimizeRulePriority: false\n"
)


def unbuildable_reason(candidate: dict) -> str:
    """Return why ``generate`` refuses ``candidate``, or ``""`` when valid."""
    name = str(candidate.get("name") or "")
    if not KUBERNETES_NAME_PATTERN.fullmatch(name):
        return "compute class name is not a valid Kubernetes name"
    primary = str(candidate.get("primary_family") or DEFAULT_PRIMARY_FAMILY)
    fallback = str(candidate.get("fallback_family") or DEFAULT_FALLBACK_FAMILY)
    if primary not in ALLOWED_MACHINE_FAMILIES or fallback not in ALLOWED_MACHINE_FAMILIES:
        return "machine family is outside the allowed GCE family list"
    if primary == fallback:
        return "primary and fallback machine families must differ"
    return ""


def generate(candidate: dict, finding_id: str) -> tuple[str, str] | None:
    """Return ``(name, yaml_text)`` for a deterministic fallback ComputeClass."""
    if unbuildable_reason(candidate):
        return None
    name = str(candidate["name"])
    primary = str(candidate.get("primary_family") or DEFAULT_PRIMARY_FAMILY)
    fallback = str(candidate.get("fallback_family") or DEFAULT_FALLBACK_FAMILY)
    cluster = str(candidate.get("cluster") or "")
    text = (
        f"# {cluster}: {KIND} for {name} ({finding_id})\n"
        "apiVersion: cloud.google.com/v1\n"
        "kind: ComputeClass\n"
        "metadata:\n"
        f"  name: {name}\n"
        "spec:\n"
        "  priorities:\n"
        f"  - machineFamily: {primary}\n"
        f"  - machineFamily: {fallback}\n"
        "  whenUnsatisfiable: ScaleUpAnyway\n"
        "  activeMigration:\n"
        "    optimizeRulePriority: false\n"
    )
    return name, text


def read_inputs(text: str) -> tuple[dict, str] | None:
    """Parse ``(candidate, finding_id)`` from a generated ComputeClass manifest."""
    header = _HEADER_RE.match(text)
    body = _BODY_RE.fullmatch(text, header.end()) if header else None
    if body is None:
        return None
    if header["name"] != body["name"]:
        return None
    if not (
        KUBERNETES_NAME_PATTERN.fullmatch(body["name"])
        and FINDING_ID_PATTERN.fullmatch(header["finding_id"])
        and CLUSTER_NAME_PATTERN.fullmatch(header["cluster"])
    ):
        return None
    candidate = {
        "cluster": header["cluster"],
        "name": body["name"],
        "object": f"ComputeClass/{body['name']}",
        "namespace": "",
        "primary_family": body["primary"],
        "fallback_family": body["fallback"],
    }
    return (candidate, header["finding_id"]) if not unbuildable_reason(candidate) else None
