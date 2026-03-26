"""
EKS Migration Planner
Generates Kubernetes Deployment manifests and Helm chart stubs
from a VM inventory produced by vm_inventory_scanner.py.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class ContainerSpec:
    image: str
    tag: str = "latest"
    port: int = 8080
    env_vars: dict[str, str] = field(default_factory=dict)
    resource_requests: dict[str, str] = field(default_factory=lambda: {"cpu": "500m", "memory": "512Mi"})
    resource_limits: dict[str, str] = field(default_factory=lambda: {"cpu": "1", "memory": "1Gi"})
    liveness_probe_path: str = "/health"
    readiness_probe_path: str = "/ready"


@dataclass
class ManifestResult:
    name: str
    namespace: str
    workload_type: str          # Deployment | StatefulSet
    manifest_path: str
    helm_chart_path: str | None
    service_manifest_path: str | None
    pvc_manifest_path: str | None


# ---------------------------------------------------------------------------
# Kubernetes manifest builders
# ---------------------------------------------------------------------------

def _safe_name(raw: str) -> str:
    """Convert a string to a Kubernetes-safe lowercase name."""
    name = raw.lower().replace("_", "-").replace(" ", "-")
    name = re.sub(r"[^a-z0-9\-]", "", name)
    return name.strip("-")[:63]


class K8sManifestBuilder:
    """Builds raw Kubernetes manifest dicts."""

    @staticmethod
    def deployment(
        name: str,
        namespace: str,
        container: ContainerSpec,
        replicas: int = 2,
        labels: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        labels = labels or {"app": name, "managed-by": "migration-planner"}
        return {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": name,
                "namespace": namespace,
                "labels": labels,
                "annotations": {
                    "migration-planner/generated": "true",
                    "migration-planner/source": "vm-inventory-scanner",
                },
            },
            "spec": {
                "replicas": replicas,
                "selector": {"matchLabels": {"app": name}},
                "strategy": {
                    "type": "RollingUpdate",
                    "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0},
                },
                "template": {
                    "metadata": {"labels": {"app": name}},
                    "spec": {
                        "containers": [
                            {
                                "name": name,
                                "image": f"{container.image}:{container.tag}",
                                "ports": [{"containerPort": container.port}],
                                "env": [
                                    {"name": k, "value": v}
                                    for k, v in container.env_vars.items()
                                ],
                                "resources": {
                                    "requests": container.resource_requests,
                                    "limits": container.resource_limits,
                                },
                                "livenessProbe": {
                                    "httpGet": {"path": container.liveness_probe_path, "port": container.port},
                                    "initialDelaySeconds": 15,
                                    "periodSeconds": 20,
                                    "failureThreshold": 3,
                                },
                                "readinessProbe": {
                                    "httpGet": {"path": container.readiness_probe_path, "port": container.port},
                                    "initialDelaySeconds": 5,
                                    "periodSeconds": 10,
                                    "failureThreshold": 3,
                                },
                            }
                        ],
                        "terminationGracePeriodSeconds": 30,
                    },
                },
            },
        }

    @staticmethod
    def stateful_set(
        name: str,
        namespace: str,
        container: ContainerSpec,
        replicas: int = 1,
        storage_size: str = "10Gi",
        storage_class: str = "gp2",
        labels: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        labels = labels or {"app": name, "managed-by": "migration-planner"}
        return {
            "apiVersion": "apps/v1",
            "kind": "StatefulSet",
            "metadata": {
                "name": name,
                "namespace": namespace,
                "labels": labels,
                "annotations": {
                    "migration-planner/generated": "true",
                    "migration-planner/workload-type": "stateful",
                },
            },
            "spec": {
                "serviceName": name,
                "replicas": replicas,
                "selector": {"matchLabels": {"app": name}},
                "template": {
                    "metadata": {"labels": {"app": name}},
                    "spec": {
                        "containers": [
                            {
                                "name": name,
                                "image": f"{container.image}:{container.tag}",
                                "ports": [{"containerPort": container.port}],
                                "env": [
                                    {"name": k, "value": v}
                                    for k, v in container.env_vars.items()
                                ],
                                "resources": {
                                    "requests": container.resource_requests,
                                    "limits": container.resource_limits,
                                },
                                "volumeMounts": [
                                    {"name": f"{name}-data", "mountPath": "/data"}
                                ],
                                "livenessProbe": {
                                    "tcpSocket": {"port": container.port},
                                    "initialDelaySeconds": 30,
                                    "periodSeconds": 10,
                                },
                                "readinessProbe": {
                                    "tcpSocket": {"port": container.port},
                                    "initialDelaySeconds": 10,
                                    "periodSeconds": 5,
                                },
                            }
                        ]
                    },
                },
                "volumeClaimTemplates": [
                    {
                        "metadata": {"name": f"{name}-data"},
                        "spec": {
                            "accessModes": ["ReadWriteOnce"],
                            "storageClassName": storage_class,
                            "resources": {"requests": {"storage": storage_size}},
                        },
                    }
                ],
            },
        }

    @staticmethod
    def service(
        name: str,
        namespace: str,
        port: int = 8080,
        service_type: str = "ClusterIP",
        labels: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        labels = labels or {"app": name}
        return {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": name, "namespace": namespace, "labels": labels},
            "spec": {
                "type": service_type,
                "selector": {"app": name},
                "ports": [{"port": 80, "targetPort": port, "protocol": "TCP"}],
            },
        }

    @staticmethod
    def persistent_volume_claim(
        name: str,
        namespace: str,
        storage_size: str = "10Gi",
        storage_class: str = "gp2",
    ) -> dict[str, Any]:
        return {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {"name": f"{name}-pvc", "namespace": namespace},
            "spec": {
                "accessModes": ["ReadWriteOnce"],
                "storageClassName": storage_class,
                "resources": {"requests": {"storage": storage_size}},
            },
        }


# ---------------------------------------------------------------------------
# Helm chart stub builder
# ---------------------------------------------------------------------------

class HelmChartBuilder:
    """Generates a minimal Helm chart directory for a workload."""

    def build(self, name: str, output_dir: Path, container: ContainerSpec) -> Path:
        chart_dir = output_dir / "helm" / name
        templates_dir = chart_dir / "templates"
        templates_dir.mkdir(parents=True, exist_ok=True)

        # Chart.yaml
        chart_yaml = {
            "apiVersion": "v2",
            "name": name,
            "description": f"Helm chart for {name} — generated by EKS Migration Planner",
            "type": "application",
            "version": "0.1.0",
            "appVersion": "1.0.0",
            "keywords": ["migration", "cloud-native"],
            "maintainers": [{"name": "DevOps Team", "email": "devops@example.com"}],
        }
        with open(chart_dir / "Chart.yaml", "w") as fh:
            yaml.dump(chart_yaml, fh, default_flow_style=False)

        # values.yaml
        values = {
            "replicaCount": 2,
            "image": {
                "repository": container.image,
                "tag": container.tag,
                "pullPolicy": "IfNotPresent",
            },
            "service": {"type": "ClusterIP", "port": container.port},
            "resources": {
                "requests": container.resource_requests,
                "limits": container.resource_limits,
            },
            "autoscaling": {
                "enabled": True,
                "minReplicas": 2,
                "maxReplicas": 10,
                "targetCPUUtilizationPercentage": 70,
            },
            "env": container.env_vars,
            "nodeSelector": {},
            "tolerations": [],
            "affinity": {},
        }
        with open(chart_dir / "values.yaml", "w") as fh:
            yaml.dump(values, fh, default_flow_style=False)

        # templates/NOTES.txt
        with open(templates_dir / "NOTES.txt", "w") as fh:
            fh.write(
                f"Chart {name} deployed successfully.\n"
                "Get the application URL by running:\n"
                f"  kubectl get svc {name} -n {{ .Release.Namespace }}\n"
            )

        # templates/_helpers.tpl
        with open(templates_dir / "_helpers.tpl", "w") as fh:
            fh.write(
                f'{{{{- define "{name}.fullname" -}}}}\n'
                f'{{{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" }}}}\n'
                "{{- end }}\n"
            )

        logger.info("Helm chart stub created at %s", chart_dir)
        return chart_dir


# ---------------------------------------------------------------------------
# Main planner class
# ---------------------------------------------------------------------------

class EKSMigrationPlanner:
    """
    Reads a VM inventory and generates Kubernetes manifests and Helm chart stubs.
    """

    def __init__(self, output_dir: str = "k8s_manifests", namespace: str = "migration"):
        self.output_dir = Path(output_dir)
        self.namespace = namespace
        self.manifest_builder = K8sManifestBuilder()
        self.helm_builder = HelmChartBuilder()
        self.results: list[ManifestResult] = []

    def _infer_container_spec(self, vm: dict[str, Any]) -> ContainerSpec:
        """Infer container spec from VM metadata."""
        tags = vm.get("tags", {})
        name = _safe_name(tags.get("Name", vm.get("instance_id", "app")))
        instance_type = vm.get("instance_type", "t3.medium")

        resources = vm.get("recommended_k8s_resources", {})

        return ContainerSpec(
            image=f"your-ecr-registry/{name}",
            tag="latest",
            port=8080,
            env_vars={
                "APP_ENV": "production",
                "INSTANCE_ID": vm.get("instance_id", ""),
                "REGION": vm.get("region", "eu-west-2"),
            },
            resource_requests=resources.get("requests", {"cpu": "500m", "memory": "512Mi"}),
            resource_limits=resources.get("limits", {"cpu": "1", "memory": "1Gi"}),
        )

    def generate_from_inventory(self, inventory: list[dict[str, Any]]) -> list[ManifestResult]:
        """Generate manifests for all VMs in the inventory."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.results = []

        for vm in inventory:
            result = self._generate_for_vm(vm)
            if result:
                self.results.append(result)

        logger.info("Generated %d manifest sets", len(self.results))
        return self.results

    def generate_from_plan_file(self, plan_file: str) -> list[ManifestResult]:
        """Load a migration plan JSON and generate manifests."""
        with open(plan_file) as fh:
            plan = json.load(fh)
        return self.generate_from_inventory(plan.get("vms", []))

    def _generate_for_vm(self, vm: dict[str, Any]) -> ManifestResult | None:
        tags = vm.get("tags", {})
        raw_name = tags.get("Name", vm.get("instance_id", "app"))
        name = _safe_name(raw_name)
        classification = vm.get("workload_classification", "stateless")
        container = self._infer_container_spec(vm)

        workload_dir = self.output_dir / name
        workload_dir.mkdir(parents=True, exist_ok=True)

        # Generate workload manifest
        if classification == "stateful":
            manifest = self.manifest_builder.stateful_set(
                name=name,
                namespace=self.namespace,
                container=container,
                replicas=1,
                storage_size="10Gi",
            )
            workload_type = "StatefulSet"
        else:
            manifest = self.manifest_builder.deployment(
                name=name,
                namespace=self.namespace,
                container=container,
                replicas=2,
            )
            workload_type = "Deployment"

        manifest_path = workload_dir / f"{name}-{workload_type.lower()}.yaml"
        with open(manifest_path, "w") as fh:
            yaml.dump(manifest, fh, default_flow_style=False)

        # Service
        svc = self.manifest_builder.service(name=name, namespace=self.namespace, port=container.port)
        svc_path = workload_dir / f"{name}-service.yaml"
        with open(svc_path, "w") as fh:
            yaml.dump(svc, fh, default_flow_style=False)

        # PVC for stateful
        pvc_path = None
        if classification == "stateful":
            pvc = self.manifest_builder.persistent_volume_claim(name=name, namespace=self.namespace)
            pvc_path = workload_dir / f"{name}-pvc.yaml"
            with open(pvc_path, "w") as fh:
                yaml.dump(pvc, fh, default_flow_style=False)

        # Helm chart stub
        helm_dir = self.helm_builder.build(name=name, output_dir=self.output_dir, container=container)

        return ManifestResult(
            name=name,
            namespace=self.namespace,
            workload_type=workload_type,
            manifest_path=str(manifest_path),
            helm_chart_path=str(helm_dir),
            service_manifest_path=str(svc_path),
            pvc_manifest_path=str(pvc_path) if pvc_path else None,
        )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(description="Generate K8s manifests from VM inventory")
    parser.add_argument("--plan", required=True, help="Path to migration_plan.json")
    parser.add_argument("--output", default="k8s_manifests", help="Output directory")
    parser.add_argument("--namespace", default="migration", help="Kubernetes namespace")
    args = parser.parse_args()

    planner = EKSMigrationPlanner(output_dir=args.output, namespace=args.namespace)
    results = planner.generate_from_plan_file(args.plan)

    print(f"Generated {len(results)} manifest sets in {args.output}/")
    for r in results:
        print(f"  {r.name}: {r.workload_type} -> {r.manifest_path}")


if __name__ == "__main__":
    main()
