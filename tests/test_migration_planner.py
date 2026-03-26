"""
Tests for migration/eks_migration_planner.py

Covers:
- Kubernetes manifest generation (Deployment, StatefulSet)
- Service manifest generation
- PVC manifest generation for stateful workloads
- Helm chart stub creation
- Name sanitisation
- Full inventory processing
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from migration.eks_migration_planner import (
    EKSMigrationPlanner,
    K8sManifestBuilder,
    HelmChartBuilder,
    ContainerSpec,
    _safe_name,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def container_spec():
    return ContainerSpec(
        image="my-registry/my-app",
        tag="v1.2.3",
        port=8080,
        env_vars={"APP_ENV": "production", "LOG_LEVEL": "info"},
        resource_requests={"cpu": "500m", "memory": "512Mi"},
        resource_limits={"cpu": "1", "memory": "1Gi"},
    )


@pytest.fixture
def builder():
    return K8sManifestBuilder()


@pytest.fixture
def planner(tmp_path):
    return EKSMigrationPlanner(output_dir=str(tmp_path / "manifests"), namespace="test-ns")


# ---------------------------------------------------------------------------
# Tests for _safe_name
# ---------------------------------------------------------------------------

class TestSafeName:
    def test_lowercase(self):
        assert _safe_name("MyApp") == "myapp"

    def test_underscores_become_hyphens(self):
        assert _safe_name("my_app_name") == "my-app-name"

    def test_spaces_become_hyphens(self):
        assert _safe_name("my app") == "my-app"

    def test_truncates_to_63_chars(self):
        long_name = "a" * 80
        assert len(_safe_name(long_name)) <= 63


# ---------------------------------------------------------------------------
# Tests for K8sManifestBuilder
# ---------------------------------------------------------------------------

class TestK8sManifestBuilder:
    def test_deployment_kind(self, builder, container_spec):
        manifest = builder.deployment("my-app", "test-ns", container_spec)
        assert manifest["kind"] == "Deployment"

    def test_deployment_api_version(self, builder, container_spec):
        manifest = builder.deployment("my-app", "test-ns", container_spec)
        assert manifest["apiVersion"] == "apps/v1"

    def test_deployment_replicas(self, builder, container_spec):
        manifest = builder.deployment("my-app", "test-ns", container_spec, replicas=3)
        assert manifest["spec"]["replicas"] == 3

    def test_deployment_has_liveness_probe(self, builder, container_spec):
        manifest = builder.deployment("my-app", "test-ns", container_spec)
        container = manifest["spec"]["template"]["spec"]["containers"][0]
        assert "livenessProbe" in container

    def test_deployment_has_readiness_probe(self, builder, container_spec):
        manifest = builder.deployment("my-app", "test-ns", container_spec)
        container = manifest["spec"]["template"]["spec"]["containers"][0]
        assert "readinessProbe" in container

    def test_deployment_has_resource_limits(self, builder, container_spec):
        manifest = builder.deployment("my-app", "test-ns", container_spec)
        container = manifest["spec"]["template"]["spec"]["containers"][0]
        assert "resources" in container
        assert "limits" in container["resources"]
        assert "requests" in container["resources"]

    def test_stateful_set_kind(self, builder, container_spec):
        manifest = builder.stateful_set("my-db", "test-ns", container_spec)
        assert manifest["kind"] == "StatefulSet"

    def test_stateful_set_has_volume_claim_templates(self, builder, container_spec):
        manifest = builder.stateful_set("my-db", "test-ns", container_spec)
        assert "volumeClaimTemplates" in manifest["spec"]
        assert len(manifest["spec"]["volumeClaimTemplates"]) > 0

    def test_stateful_set_storage_size(self, builder, container_spec):
        manifest = builder.stateful_set("my-db", "test-ns", container_spec, storage_size="50Gi")
        vct = manifest["spec"]["volumeClaimTemplates"][0]
        assert vct["spec"]["resources"]["requests"]["storage"] == "50Gi"

    def test_service_kind(self, builder):
        svc = builder.service("my-app", "test-ns", port=8080)
        assert svc["kind"] == "Service"

    def test_service_selector_matches_name(self, builder):
        svc = builder.service("my-app", "test-ns", port=8080)
        assert svc["spec"]["selector"]["app"] == "my-app"

    def test_pvc_kind(self, builder):
        pvc = builder.persistent_volume_claim("my-db", "test-ns")
        assert pvc["kind"] == "PersistentVolumeClaim"

    def test_pvc_access_mode(self, builder):
        pvc = builder.persistent_volume_claim("my-db", "test-ns")
        assert "ReadWriteOnce" in pvc["spec"]["accessModes"]


# ---------------------------------------------------------------------------
# Tests for HelmChartBuilder
# ---------------------------------------------------------------------------

class TestHelmChartBuilder:
    def test_helm_creates_chart_yaml(self, container_spec, tmp_path):
        builder = HelmChartBuilder()
        chart_dir = builder.build("my-app", tmp_path, container_spec)
        assert (chart_dir / "Chart.yaml").exists()

    def test_helm_creates_values_yaml(self, container_spec, tmp_path):
        builder = HelmChartBuilder()
        chart_dir = builder.build("my-app", tmp_path, container_spec)
        assert (chart_dir / "values.yaml").exists()

    def test_helm_chart_yaml_has_name(self, container_spec, tmp_path):
        builder = HelmChartBuilder()
        chart_dir = builder.build("my-app", tmp_path, container_spec)
        with open(chart_dir / "Chart.yaml") as fh:
            chart = yaml.safe_load(fh)
        assert chart["name"] == "my-app"

    def test_helm_values_has_image(self, container_spec, tmp_path):
        builder = HelmChartBuilder()
        chart_dir = builder.build("my-app", tmp_path, container_spec)
        with open(chart_dir / "values.yaml") as fh:
            values = yaml.safe_load(fh)
        assert "image" in values
        assert values["image"]["repository"] == "my-registry/my-app"

    def test_helm_values_has_autoscaling(self, container_spec, tmp_path):
        builder = HelmChartBuilder()
        chart_dir = builder.build("my-app", tmp_path, container_spec)
        with open(chart_dir / "values.yaml") as fh:
            values = yaml.safe_load(fh)
        assert "autoscaling" in values
        assert values["autoscaling"]["enabled"] is True


# ---------------------------------------------------------------------------
# Tests for EKSMigrationPlanner end-to-end
# ---------------------------------------------------------------------------

class TestEKSMigrationPlanner:
    def test_generate_from_inventory_returns_results(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        assert len(results) == len(sample_vm_inventory)

    def test_stateless_generates_deployment(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        stateless_results = [r for r in results if r.workload_type == "Deployment"]
        assert len(stateless_results) > 0

    def test_stateful_generates_statefulset(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        stateful_results = [r for r in results if r.workload_type == "StatefulSet"]
        assert len(stateful_results) > 0

    def test_stateful_has_pvc_path(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        stateful_results = [r for r in results if r.workload_type == "StatefulSet"]
        assert all(r.pvc_manifest_path is not None for r in stateful_results)

    def test_manifest_files_are_created(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        for r in results:
            assert Path(r.manifest_path).exists(), f"Manifest not found: {r.manifest_path}"

    def test_service_files_are_created(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        for r in results:
            assert Path(r.service_manifest_path).exists()

    def test_helm_chart_directories_created(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        for r in results:
            assert Path(r.helm_chart_path).is_dir()

    def test_generate_from_plan_file(self, planner, sample_migration_plan):
        results = planner.generate_from_plan_file(sample_migration_plan)
        assert len(results) > 0

    def test_deployment_yaml_is_valid(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        deployments = [r for r in results if r.workload_type == "Deployment"]
        for r in deployments:
            with open(r.manifest_path) as fh:
                manifest = yaml.safe_load(fh)
            assert manifest["kind"] == "Deployment"
            assert "spec" in manifest

    def test_statefulset_yaml_is_valid(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        stateful = [r for r in results if r.workload_type == "StatefulSet"]
        for r in stateful:
            with open(r.manifest_path) as fh:
                manifest = yaml.safe_load(fh)
            assert manifest["kind"] == "StatefulSet"
            assert "volumeClaimTemplates" in manifest["spec"]

    def test_namespace_is_set_correctly(self, planner, sample_vm_inventory):
        results = planner.generate_from_inventory(sample_vm_inventory)
        for r in results:
            assert r.namespace == "test-ns"
