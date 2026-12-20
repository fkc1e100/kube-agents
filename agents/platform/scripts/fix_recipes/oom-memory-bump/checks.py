"""Safety checks for the `oom-memory-bump` recipe. Stdlib only."""

from __future__ import annotations

from typing import Any

READ_KINDS = "deployments,pods"
read_kinds = READ_KINDS
PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"
TARGET_IN_SCOPE = "target-in-scope"
OOM_OBSERVED = "oom-observed"
CHECK_NAMES = (TARGET_IN_SCOPE, OOM_OBSERVED)
SYSTEM_NAMESPACES = frozenset({
    "kube-system", "kube-public", "kube-node-lease", "gmp-system", "gmp-public", "gke-gmp-system",
})
SYSTEM_NAMESPACE_PREFIXES = ("gke-", "config-management-")
OOM_REASON = "OOMKilled"


def _result(name: str, passed: bool, detail: str, status: str | None = None) -> dict[str, Any]:
    return {"name": name, "passed": passed, "detail": detail, "status": status or (PASS if passed else FAIL)}


def unanswered(detail: str) -> list[dict[str, Any]]:
    return [_result(name, False, detail, UNKNOWN) for name in CHECK_NAMES]


def _pod_has_oom(pod: dict[str, Any], deployment_name: str) -> bool:
    owners = (pod.get("metadata") or {}).get("ownerReferences") or []
    owned = any(
        ref.get("kind") == "ReplicaSet" and str(ref.get("name") or "").startswith(f"{deployment_name}-")
        for ref in owners
        if isinstance(ref, dict)
    )
    if not owned:
        return False
    statuses = (pod.get("status") or {}).get("containerStatuses") or []
    for cs in statuses:
        if not isinstance(cs, dict):
            continue
        last_term = (cs.get("lastState") or {}).get("terminated") or {}
        curr_term = (cs.get("state") or {}).get("terminated") or {}
        if last_term.get("reason") == OOM_REASON or curr_term.get("reason") == OOM_REASON:
            return True
    return False


def checks(change: Any, live: dict[str, Any]) -> list[dict[str, Any]]:
    """Verify the target Deployment is in scope and has an observed OOMKilled pod."""
    namespace = str(getattr(change, "namespace", "") or "")
    obj = str(getattr(change, "object", "") or "")
    kind, _, name = obj.partition("/")
    if not name:
        name = str(getattr(change, "name", "") or "")
        kind = str(getattr(change, "object_kind", "") or "Deployment")
    if namespace in SYSTEM_NAMESPACES or namespace.startswith(SYSTEM_NAMESPACE_PREFIXES):
        return [_result(TARGET_IN_SCOPE, False, f"{namespace} is a system namespace"),
                _result(OOM_OBSERVED, False, "skipped because namespace is out of scope", UNKNOWN)]
    items = [i for i in live.get("items") or [] if isinstance(i, dict) and (i.get("metadata") or {}).get("namespace") == namespace]
    workload = next((i for i in items if i.get("kind") == kind and (i.get("metadata") or {}).get("name") == name), None)
    if workload is None:
        return unanswered(f"{kind}/{name} in {namespace} was not found")
    replicas = (workload.get("spec") or {}).get("replicas", 1)
    oom_found = any(i.get("kind") == "Pod" and _pod_has_oom(i, name) for i in items)
    return [
        _result(TARGET_IN_SCOPE, replicas != 0, f"{kind}/{name}: replicas={replicas}"),
        _result(OOM_OBSERVED, oom_found, "OOMKilled observed on pod" if oom_found else "no OOMKilled pod observed in namespace"),
    ]
