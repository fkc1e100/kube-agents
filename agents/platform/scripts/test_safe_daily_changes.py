#!/usr/bin/env python3
"""Unit tests for vulnerability_audit, deprecated_api_check, and new fix recipes."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import automerge_edit  # noqa: E402
import automerge_eligibility  # noqa: E402
import deprecated_api_check  # noqa: E402
import vulnerability_audit  # noqa: E402
from fix_recipes import registry  # noqa: E402


def _make_diff(path: str, base: str, head: str) -> str:
    old_blob = automerge_edit.git_blob_id(base)[:12]
    new_blob = automerge_edit.git_blob_id(head)[:12]
    old_lines = base[:-1].split("\n")
    new_lines = head[:-1].split("\n")
    idx = next(i for i, (a, b) in enumerate(zip(old_lines, new_lines, strict=True)) if a != b)
    start = max(0, idx - 1)
    end = min(len(old_lines), idx + 2)
    body = []
    for i in range(start, end):
        if old_lines[i] == new_lines[i]:
            body.append(f" {old_lines[i]}")
        else:
            body.append(f"-{old_lines[i]}")
            body.append(f"+{new_lines[i]}")
    count = end - start
    return "\n".join(
        [
            f"diff --git a/{path} b/{path}",
            f"index {old_blob}..{new_blob} 100644",
            f"--- a/{path}",
            f"+++ b/{path}",
            f"@@ -{start + 1},{count} +{start + 1},{count} @@",
            *body,
        ]
    ) + "\n"


def _make_added_diff(path: str, text: str) -> str:
    lines = text[:-1].split("\n")
    return "\n".join(
        [
            f"diff --git a/{path} b/{path}",
            "new file mode 100644",
            "index 0000000..1111111",
            "--- /dev/null",
            f"+++ b/{path}",
            f"@@ -0,0 +1,{len(lines)} @@",
            *(f"+{line}" for line in lines),
        ]
    ) + "\n"


class VulnerabilityAuditTest(unittest.TestCase):
    def test_normalizes_real_nodepool_schema_and_active_deployment_hint(self):
        nodepool_entry = {
            "jsonPayload": {
                "eventTime": "2026-12-19T13:28:36.529076942Z",
                "finding": "GCP-2026-071-cos",
                "resourceName": "container.googleapis.com/v1/namespaces//NodePool/pool-4",
                "severity": "SEVERITY_HIGH",
                "state": "REMEDIATED",
            },
            "resource": {"labels": {"cluster_name": "hello-cluster", "location": "us-east1", "project_id": "p1"}},
        }
        workload_entry = {
            "jsonPayload": {
                "finding": "CVE-2024-12345",
                "resourceName": "container.googleapis.com/v1/namespaces/demo/Deployment/web",
                "severity": "SEVERITY_CRITICAL",
                "state": "ACTIVE",
                "vulnerability": {"image": "nginx:1.25.0", "packageName": "openssl", "fixedPackageVersion": "3.0.15"},
            },
            "resource": {"labels": {"cluster_name": "c1", "location": "us-central1", "project_id": "p1"}},
        }
        report = vulnerability_audit.build_report(
            ["p1"],
            {
                "p1": [
                    {"name": "c1", "location": "us-central1", "status": "RUNNING",
                     "securityPostureConfig": {"mode": "BASIC", "vulnerabilityMode": "VULNERABILITY_BASIC"}},
                    {"name": "c2", "location": "us-east1", "status": "RUNNING", "securityPostureConfig": {}},
                ]
            },
            {"p1": [nodepool_entry, workload_entry]},
            {},
            days=7,
        )
        self.assertEqual(report["summary"]["clustersScanningEnabled"], 1)
        self.assertEqual(report["summary"]["clustersScanningDisabled"], 1)
        self.assertEqual(report["summary"]["findingsActive"], 1)
        self.assertEqual(report["summary"]["findingsRemediated"], 1)
        self.assertEqual(report["summary"]["cveImageBumpCandidates"], 1)
        self.assertEqual(report["findings"][0]["finding"], "CVE-2024-12345")
        self.assertEqual(report["findings"][0]["recipeHint"], "cve-image-bump")
        self.assertIn("CVE-2024-12345", vulnerability_audit.render_markdown(report))


class DeprecatedApiCheckTest(unittest.TestCase):
    def test_detects_and_proposes_human_reviewed_bump(self):
        src = (
            "apiVersion: policy/v1beta1\n"
            "kind: PodDisruptionBudget\n"
            "metadata:\n"
            "  name: web-pdb\n"
            "  namespace: demo\n"
            "spec:\n"
            "  maxUnavailable: 1\n"
        )
        updated, findings = deprecated_api_check.propose_api_bump(src)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["targetApiVersion"], "policy/v1")
        self.assertFalse(findings[0]["autoMergeEligible"])
        self.assertEqual(findings[0]["reviewPolicy"], "requires-human-review")
        self.assertIn("apiVersion: policy/v1\n", updated)
        self.assertNotIn("v1beta1", updated)

    def test_registry_still_forbids_api_version_in_edit_paths(self):
        bad = (
            "kind: deprecated-api-bump\n"
            "name: deprecated api fixes\n"
            "title: Deprecated APIs\n"
            "dial_environment: dev\n"
            "verify: edit-manifest\n"
            "edit_api_version: policy/v1\n"
            "edit_kind: PodDisruptionBudget\n"
            "edit_paths: apiVersion\n"
        )
        with self.assertRaises(registry.RecipeError):
            registry.parse(bad)


class CveImageBumpRecipeTest(unittest.TestCase):
    def test_allowed_edit_accepts_same_major_and_digest_and_rejects_unsafe(self):
        fix = registry.generator("cve-image-bump")
        path = ("spec", "template", "spec", "containers", 0, "image")
        self.assertTrue(fix.allowed_edit(path, "nginx:1.25.0", "nginx:1.25.4"))
        self.assertTrue(fix.allowed_edit(path, "nginx:1.25.0", "nginx:1.27.3"))
        self.assertTrue(
            fix.allowed_edit(
                path,
                "us-central1-docker.pkg.dev/p/r/app:latest",
                "us-central1-docker.pkg.dev/p/r/app@sha256:" + "a" * 64,
            )
        )
        self.assertFalse(fix.allowed_edit(path, "nginx:1.25.0", "nginx:latest"))
        self.assertFalse(fix.allowed_edit(path, "nginx:1.25.0", "nginx:2.0.0"))
        self.assertFalse(fix.allowed_edit(path, "nginx:1.25.4", "nginx:1.25.0"))
        self.assertFalse(fix.allowed_edit(path, "nginx:1.25.0", "evil.example/nginx:1.25.4"))

    def test_verify_edited_manifest_and_checks(self):
        recipe = registry.recipe("cve-image-bump")
        fix = registry.generator("cve-image-bump")
        base = (
            "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: web\n  namespace: demo\n"
            'spec:\n  replicas: 2\n  template:\n    spec:\n      containers:\n      - name: web\n        image: "nginx:1.25.0"\n'
        )
        head = base.replace('"nginx:1.25.0"', '"nginx:1.27.3"')
        path = "clusters/platform-agent-host/demo/web.yaml"
        verified = automerge_edit.verify_edited_manifest(recipe, fix, _make_diff(path, base, head), path, base, head)
        self.assertEqual(verified.kind, "cve-image-bump")
        live = {
            "items": [
                {
                    "kind": "Deployment",
                    "metadata": {"name": "web", "namespace": "demo"},
                    "spec": {"replicas": 2, "template": {"spec": {"containers": [{"image": "nginx:1.25.0"}]}}},
                }
            ]
        }
        change = SimpleNamespace(object="Deployment/web", namespace="demo", name="web", changes=verified.changes)
        results = registry.checks_module("cve-image-bump").checks(change, live)
        self.assertTrue(all(r["passed"] for r in results))


class OomMemoryBumpRecipeTest(unittest.TestCase):
    def test_bounded_increase_and_checks(self):
        recipe = registry.recipe("oom-memory-bump")
        fix = registry.generator("oom-memory-bump")
        path_tuple = ("spec", "template", "spec", "containers", 0, "resources", "limits", "memory")
        self.assertTrue(fix.allowed_edit(path_tuple, "64Mi", "128Mi"))
        self.assertFalse(fix.allowed_edit(path_tuple, "64Mi", "129Mi"))
        self.assertFalse(fix.allowed_edit(path_tuple, "64Mi", "32Mi"))
        self.assertFalse(fix.allowed_edit(path_tuple, "12Gi", "20Gi"))

        base = (
            "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: mem\n  namespace: demo\n"
            "spec:\n  replicas: 1\n  template:\n    spec:\n      containers:\n      - name: app\n"
            '        resources:\n          limits:\n            memory: "64Mi"\n'
        )
        head = base.replace('"64Mi"', '"128Mi"')
        rel = "clusters/platform-agent-host/demo/mem.yaml"
        verified = automerge_edit.verify_edited_manifest(recipe, fix, _make_diff(rel, base, head), rel, base, head)
        self.assertEqual(verified.kind, "oom-memory-bump")
        live = {
            "items": [
                {"kind": "Deployment", "metadata": {"name": "mem", "namespace": "demo"}, "spec": {"replicas": 1}},
                {
                    "kind": "Pod",
                    "metadata": {"name": "mem-abc-123", "namespace": "demo", "ownerReferences": [{"kind": "ReplicaSet", "name": "mem-abc"}]},
                    "status": {"containerStatuses": [{"lastState": {"terminated": {"reason": "OOMKilled"}}}]},
                },
            ]
        }
        change = SimpleNamespace(object="Deployment/mem", namespace="demo", name="mem")
        results = registry.checks_module("oom-memory-bump").checks(change, live)
        self.assertTrue(all(r["passed"] for r in results))


class ComputeClassFallbackRecipeTest(unittest.TestCase):
    def test_round_trip_and_broker_verify_added_manifest(self):
        fix = registry.generator("computeclass-fallback")
        candidate = {
            "cluster": "kube-agents-demo-01/us-central1/platform-agent-host",
            "name": "demo-fallback-cc",
            "primary_family": "c4",
            "fallback_family": "n2",
        }
        name, text = fix.generate(candidate, "cc-001")
        rel = f"clusters/platform-agent-host/computeclasses/{name}.yaml"
        verified = automerge_eligibility.verify_added_manifest("computeclass-fallback", _make_added_diff(rel, text))
        self.assertIsNotNone(verified)
        self.assertEqual(verified.name, "demo-fallback-cc")
        checks_mod = registry.checks_module("computeclass-fallback")
        self.assertTrue(all(r["passed"] for r in checks_mod.checks(verified, {"items": []})))
        self.assertFalse(all(r["passed"] for r in checks_mod.checks(verified, {"items": [{"metadata": {"name": "demo-fallback-cc"}}]})))


if __name__ == "__main__":
    unittest.main()
