#!/usr/bin/env python3
"""Deprecated Kubernetes apiVersion scanner and human-reviewed bump helper.

``fix_recipes/registry.py`` deliberately forbids ``apiVersion`` inside
``edit_paths`` (``EDIT_FORBIDDEN_SEGMENTS``), so deprecated API migrations never
take the auto-merge path. This helper detects deprecated or removed
``apiVersion`` values in GitOps manifests (and optionally reads GKE audit logs
stamped with ``k8s.io/deprecated``), emitting structured findings and proposed
manifest text flagged ``requires-human-review`` for ``submit-suggestion`` and
``post-merge-check``.

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import logging_reads  # noqa: E402

#: Mapping of (old_api_version, kind) -> (new_api_version, removed_in_minor, note).
DEPRECATED_API_MAP: dict[tuple[str, str], tuple[str, str, str]] = {
    ("policy/v1beta1", "PodDisruptionBudget"): (
        "policy/v1",
        "1.25",
        "Removed in Kubernetes 1.25; verify selector semantics match policy/v1.",
    ),
    ("networking.k8s.io/v1beta1", "Ingress"): (
        "networking.k8s.io/v1",
        "1.22",
        "Removed in Kubernetes 1.22; review pathType and backend.service fields.",
    ),
    ("autoscaling/v2beta2", "HorizontalPodAutoscaler"): (
        "autoscaling/v2",
        "1.26",
        "Removed in Kubernetes 1.26; schema maps directly to autoscaling/v2.",
    ),
    ("autoscaling/v2beta1", "HorizontalPodAutoscaler"): (
        "autoscaling/v2",
        "1.25",
        "Removed in Kubernetes 1.25; verify metrics[] structure for autoscaling/v2.",
    ),
    ("batch/v1beta1", "CronJob"): (
        "batch/v1",
        "1.25",
        "Removed in Kubernetes 1.25; schema maps directly to batch/v1.",
    ),
    ("rbac.authorization.k8s.io/v1beta1", "ClusterRole"): (
        "rbac.authorization.k8s.io/v1",
        "1.22",
        "Removed in Kubernetes 1.22; schema maps directly to rbac.authorization.k8s.io/v1.",
    ),
    ("rbac.authorization.k8s.io/v1beta1", "ClusterRoleBinding"): (
        "rbac.authorization.k8s.io/v1",
        "1.22",
        "Removed in Kubernetes 1.22; schema maps directly to rbac.authorization.k8s.io/v1.",
    ),
    ("rbac.authorization.k8s.io/v1beta1", "Role"): (
        "rbac.authorization.k8s.io/v1",
        "1.22",
        "Removed in Kubernetes 1.22; schema maps directly to rbac.authorization.k8s.io/v1.",
    ),
    ("rbac.authorization.k8s.io/v1beta1", "RoleBinding"): (
        "rbac.authorization.k8s.io/v1",
        "1.22",
        "Removed in Kubernetes 1.22; schema maps directly to rbac.authorization.k8s.io/v1.",
    ),
}
YAML_SUFFIXES = (".yaml", ".yml")
DOC_SPLIT_RE = re.compile(r"^---[ \t]*$", re.MULTILINE)
API_VERSION_LINE_RE = re.compile(r"^(apiVersion:[ \t]*)(?P<value>[^\s#]+)(.*)$", re.MULTILINE)
KIND_LINE_RE = re.compile(r"^kind:[ \t]*(?P<value>[^\s#]+)", re.MULTILINE)
NAME_LINE_RE = re.compile(r"^  name:[ \t]*(?P<value>[^\s#]+)", re.MULTILINE)
NS_LINE_RE = re.compile(r"^  namespace:[ \t]*(?P<value>[^\s#]+)", re.MULTILINE)
DEPRECATED_AUDIT_FILTER = 'protoPayload.metadata."k8s.io/deprecated"="true"'
DEFAULT_DAYS = 7
DEFAULT_LIMIT = 200
GCLOUD_TIMEOUT_SECONDS = 60
REVIEW_POLICY = "requires-human-review"
EXIT_OK = 0
EXIT_BAD_ARGS = 2


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def scan_manifest_text(text: str, source_path: str) -> list[dict[str, Any]]:
    """Return deprecated-API findings for every YAML document in ``text``."""
    findings: list[dict[str, Any]] = []
    for doc_index, chunk in enumerate(DOC_SPLIT_RE.split(text)):
        api_match = API_VERSION_LINE_RE.search(chunk)
        kind_match = KIND_LINE_RE.search(chunk)
        if not api_match or not kind_match:
            continue
        api_version = _strip_quotes(api_match.group("value"))
        kind = _strip_quotes(kind_match.group("value"))
        rule = DEPRECATED_API_MAP.get((api_version, kind))
        if rule is None:
            continue
        replacement, removed_in, note = rule
        name_match = NAME_LINE_RE.search(chunk)
        ns_match = NS_LINE_RE.search(chunk)
        findings.append(
            {
                "path": source_path,
                "documentIndex": doc_index,
                "kind": kind,
                "name": _strip_quotes(name_match.group("value")) if name_match else "",
                "namespace": _strip_quotes(ns_match.group("value")) if ns_match else "",
                "currentApiVersion": api_version,
                "targetApiVersion": replacement,
                "removedIn": removed_in,
                "note": note,
                "reviewPolicy": REVIEW_POLICY,
                "autoMergeEligible": False,
                "autoMergeBlockedReason": "apiVersion is forbidden in fix_recipes edit_paths (EDIT_FORBIDDEN_SEGMENTS)",
            }
        )
    return findings


def propose_api_bump(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Rewrite matching deprecated ``apiVersion`` lines for human-reviewed PRs."""
    findings = scan_manifest_text(text, source_path="<inline>")
    if not findings:
        return text, []
    parts = re.split(r"(^---[ \t]*$)", text, flags=re.MULTILINE)
    doc_idx = 0
    for i, part in enumerate(parts):
        if DOC_SPLIT_RE.fullmatch(part):
            continue
        api_match = API_VERSION_LINE_RE.search(part)
        kind_match = KIND_LINE_RE.search(part)
        if api_match and kind_match:
            api_version = _strip_quotes(api_match.group("value"))
            kind = _strip_quotes(kind_match.group("value"))
            rule = DEPRECATED_API_MAP.get((api_version, kind))
            if rule is not None:
                replacement = rule[0]
                parts[i] = API_VERSION_LINE_RE.sub(
                    lambda m: f"{m.group(1)}{replacement}{m.group(3)}",
                    part,
                    count=1,
                )
        doc_idx += 1
    _ = doc_idx
    return "".join(parts), findings


def scan_path(target: Path) -> list[dict[str, Any]]:
    """Scan one file or recursively scan YAML files under a directory."""
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(p for p in target.rglob("*") if p.is_file() and p.suffix in YAML_SUFFIXES)
    else:
        return []
    results: list[dict[str, Any]] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        results.extend(scan_manifest_text(text, str(path)))
    return results


def read_audit_deprecations(project: str, days: int, limit: int) -> tuple[list[dict[str, Any]], str]:
    """Read ``k8s.io/deprecated`` audit entries from Cloud Logging for ``project``."""
    filter_text = logging_reads.freshness_filter(DEPRECATED_AUDIT_FILTER, timedelta(days=days))
    relayed = logging_reads.read_json(project, filter_text, limit, timeout_s=GCLOUD_TIMEOUT_SECONDS)
    raw = relayed
    if raw is None:
        try:
            proc = subprocess.run(
                ["gcloud", "logging", "read", filter_text, "--project", project, "--limit", str(limit), "--format=json"],
                capture_output=True,
                text=True,
                timeout=GCLOUD_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return [], str(exc)
        if proc.returncode != 0:
            return [], (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
        raw = proc.stdout
    try:
        entries = json.loads(raw or "[]")
    except json.JSONDecodeError as exc:
        return [], f"invalid logging JSON: {exc}"
    if not isinstance(entries, list):
        return [], "logging response was not a list"
    rows: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        proto = entry.get("protoPayload") if isinstance(entry.get("protoPayload"), dict) else {}
        meta = proto.get("metadata") if isinstance(proto.get("metadata"), dict) else {}
        labels = ((entry.get("resource") or {}).get("labels") or {}) if isinstance(entry.get("resource"), dict) else {}
        rows.append(
            {
                "project": project,
                "cluster": str(labels.get("cluster_name") or ""),
                "location": str(labels.get("location") or ""),
                "methodName": str(proto.get("methodName") or ""),
                "resourceName": str(proto.get("resourceName") or ""),
                "warning": str(meta.get("k8s.io/deprecated-warning") or ""),
                "timestamp": str(entry.get("timestamp") or ""),
            }
        )
    return rows, ""


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Detect deprecated Kubernetes apiVersion manifests and propose human-reviewed bumps.")
    parser.add_argument("--path", action="append", default=[], help="Manifest file or directory to scan (repeatable).")
    parser.add_argument("--project", action="append", default=[], help="Optional GCP project to query k8s.io/deprecated audit logs.")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help=f"Audit log lookback in days (default: {DEFAULT_DAYS}).")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help=f"Max audit log entries per project (default: {DEFAULT_LIMIT}).")
    parser.add_argument("--emit-patch", default="", help="Write proposed rewritten manifest for one --path file (still requires human review).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.days < 1 or args.limit < 1:
        print("deprecated_api_check: --days and --limit must be >= 1", file=sys.stderr)
        return EXIT_BAD_ARGS
    if args.emit_patch:
        if len(args.path) != 1 or not Path(args.path[0]).is_file():
            print("deprecated_api_check: --emit-patch requires exactly one --path file", file=sys.stderr)
            return EXIT_BAD_ARGS
        src = Path(args.path[0])
        updated, findings = propose_api_bump(src.read_text(encoding="utf-8"))
        out = Path(args.emit_patch)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(updated, encoding="utf-8")
        print(json.dumps({"source": str(src), "output": str(out), "reviewPolicy": REVIEW_POLICY, "findings": findings}, indent=2))
        return EXIT_OK

    manifest_findings: list[dict[str, Any]] = []
    for raw_path in args.path:
        manifest_findings.extend(scan_path(Path(raw_path)))

    audit_findings: list[dict[str, Any]] = []
    audit_errors: dict[str, str] = {}
    for project in args.project:
        rows, err = read_audit_deprecations(project, args.days, args.limit)
        audit_findings.extend(rows)
        if err:
            audit_errors[project] = err

    print(
        json.dumps(
            {
                "reviewPolicy": REVIEW_POLICY,
                "autoMergeEligible": False,
                "manifestFindings": manifest_findings,
                "auditFindings": audit_findings,
                "errors": audit_errors,
            },
            indent=2,
        )
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
