"""
VM Inventory Scanner
Scans EC2 Linux instances, classifies workloads as stateless or stateful,
and generates a structured migration plan for cloud-native adoption.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class VolumeInfo:
    volume_id: str
    device_name: str
    size_gb: int
    volume_type: str
    encrypted: bool
    iops: int = 0


@dataclass
class VMInventoryItem:
    instance_id: str
    instance_type: str
    state: str
    private_ip: str
    public_ip: str | None
    region: str
    availability_zone: str
    platform: str
    tags: dict[str, str]
    volumes: list[VolumeInfo]
    security_groups: list[str]
    subnet_id: str
    vpc_id: str
    launch_time: str
    workload_classification: str = "unknown"
    migration_priority: str = "medium"
    migration_complexity: str = "low"
    estimated_migration_hours: int = 4
    recommended_k8s_resources: dict[str, Any] = field(default_factory=dict)
    migration_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MigrationPlan:
    scan_timestamp: str
    region: str
    total_vms: int
    stateless_count: int
    stateful_count: int
    high_priority: int
    medium_priority: int
    low_priority: int
    estimated_total_hours: int
    vms: list[VMInventoryItem]
    migration_waves: list[dict[str, Any]]
    prerequisites: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "scan_timestamp": self.scan_timestamp,
            "region": self.region,
            "summary": {
                "total_vms": self.total_vms,
                "stateless_count": self.stateless_count,
                "stateful_count": self.stateful_count,
                "high_priority": self.high_priority,
                "medium_priority": self.medium_priority,
                "low_priority": self.low_priority,
                "estimated_total_hours": self.estimated_total_hours,
            },
            "vms": [vm.to_dict() for vm in self.vms],
            "migration_waves": self.migration_waves,
            "prerequisites": self.prerequisites,
        }


# ---------------------------------------------------------------------------
# Workload classification helpers
# ---------------------------------------------------------------------------

STATEFUL_INDICATORS = {
    "tags": ["database", "db", "postgres", "mysql", "redis", "mongodb", "kafka", "elasticsearch"],
    "instance_types": ["r5", "r6", "x1", "x2", "i3", "i4"],
}

STATELESS_INDICATORS = {
    "tags": ["web", "api", "frontend", "backend", "worker", "job", "microservice"],
    "instance_types": ["t3", "t4", "c5", "c6", "m5", "m6"],
}

K8S_RESOURCE_MAP = {
    "t3.micro":   {"requests": {"cpu": "250m",  "memory": "256Mi"},  "limits": {"cpu": "500m",  "memory": "512Mi"}},
    "t3.small":   {"requests": {"cpu": "500m",  "memory": "512Mi"},  "limits": {"cpu": "1",     "memory": "1Gi"}},
    "t3.medium":  {"requests": {"cpu": "1",     "memory": "1Gi"},    "limits": {"cpu": "2",     "memory": "2Gi"}},
    "t3.large":   {"requests": {"cpu": "2",     "memory": "2Gi"},    "limits": {"cpu": "4",     "memory": "4Gi"}},
    "t3.xlarge":  {"requests": {"cpu": "4",     "memory": "4Gi"},    "limits": {"cpu": "8",     "memory": "8Gi"}},
    "m5.large":   {"requests": {"cpu": "2",     "memory": "4Gi"},    "limits": {"cpu": "4",     "memory": "8Gi"}},
    "m5.xlarge":  {"requests": {"cpu": "4",     "memory": "8Gi"},    "limits": {"cpu": "8",     "memory": "16Gi"}},
    "c5.large":   {"requests": {"cpu": "2",     "memory": "2Gi"},    "limits": {"cpu": "4",     "memory": "4Gi"}},
    "r5.large":   {"requests": {"cpu": "2",     "memory": "8Gi"},    "limits": {"cpu": "4",     "memory": "16Gi"}},
}


def classify_workload(instance: dict[str, Any]) -> tuple[str, str, int]:
    """
    Classify an EC2 instance as stateless or stateful.

    Returns:
        tuple of (classification, priority, estimated_hours)
    """
    tags = {t["Key"].lower(): t["Value"].lower() for t in instance.get("Tags", [])}
    instance_type = instance.get("InstanceType", "").split(".")[0].lower()
    volumes = instance.get("BlockDeviceMappings", [])

    classification = "stateless"
    priority = "medium"
    hours = 4
    notes = []

    # Check tag-based indicators
    all_tag_values = " ".join(tags.values()) + " " + " ".join(tags.keys())

    for keyword in STATEFUL_INDICATORS["tags"]:
        if keyword in all_tag_values:
            classification = "stateful"
            priority = "low"
            hours = 16
            notes.append(f"Stateful indicator found in tags: {keyword}")
            break

    # Additional volume checks — multiple large volumes indicate stateful
    if len(volumes) > 1:
        classification = "stateful"
        notes.append(f"Multiple volumes attached ({len(volumes)}): indicates stateful workload")

    # Instance family check for memory-heavy instances (often databases)
    if instance_type in STATEFUL_INDICATORS["instance_types"]:
        classification = "stateful"
        priority = "low"
        hours = max(hours, 24)
        notes.append(f"Memory-optimized instance type suggests stateful workload: {instance_type}")

    # Determine priority
    for keyword in ["web", "api", "frontend"]:
        if keyword in all_tag_values:
            priority = "high"
            hours = min(hours, 8)
            notes.append(f"Customer-facing workload detected: {keyword}")
            break

    # Name tag heuristics
    name = tags.get("name", "")
    if any(kw in name for kw in ["prod", "production"]):
        priority = "high"

    return classification, priority, hours


def get_recommended_resources(instance_type: str) -> dict[str, Any]:
    """Return recommended Kubernetes resource requests/limits for an instance type."""
    return K8S_RESOURCE_MAP.get(
        instance_type,
        {
            "requests": {"cpu": "500m", "memory": "512Mi"},
            "limits": {"cpu": "1", "memory": "1Gi"},
        },
    )


# ---------------------------------------------------------------------------
# Main scanner class
# ---------------------------------------------------------------------------

class VMInventoryScanner:
    """Scans EC2 instances and builds a migration plan."""

    def __init__(self, region: str = "eu-west-2", session: boto3.Session | None = None):
        self.region = region
        self.session = session or boto3.Session(region_name=region)
        self.ec2 = self.session.client("ec2", region_name=region)
        self._inventory: list[VMInventoryItem] = []

    def _get_volume_details(self, block_device_mappings: list[dict]) -> list[VolumeInfo]:
        """Extract volume information from block device mappings."""
        volumes = []
        for bdm in block_device_mappings:
            ebs = bdm.get("Ebs", {})
            volumes.append(
                VolumeInfo(
                    volume_id=ebs.get("VolumeId", ""),
                    device_name=bdm.get("DeviceName", ""),
                    size_gb=ebs.get("VolumeSize", 0),
                    volume_type=ebs.get("VolumeType", "gp2"),
                    encrypted=ebs.get("Encrypted", False),
                    iops=ebs.get("Iops", 0),
                )
            )
        return volumes

    def scan(
        self,
        filters: list[dict] | None = None,
        instance_ids: list[str] | None = None,
    ) -> list[VMInventoryItem]:
        """
        Scan EC2 instances and classify workloads.

        Args:
            filters: Optional EC2 describe_instances filters
            instance_ids: Optional list of specific instance IDs

        Returns:
            List of VMInventoryItem objects
        """
        default_filters = [
            {"Name": "platform", "Values": [""]},  # Linux (empty = Linux)
        ]
        filters = filters or [{"Name": "instance-state-name", "Values": ["running", "stopped"]}]

        kwargs: dict[str, Any] = {"Filters": filters}
        if instance_ids:
            kwargs["InstanceIds"] = instance_ids

        self._inventory = []

        try:
            paginator = self.ec2.get_paginator("describe_instances")
            for page in paginator.paginate(**kwargs):
                for reservation in page.get("Reservations", []):
                    for instance in reservation.get("Instances", []):
                        item = self._process_instance(instance)
                        self._inventory.append(item)
        except ClientError as exc:
            logger.error("Failed to describe EC2 instances: %s", exc)
            raise

        logger.info("Scanned %d EC2 instances in %s", len(self._inventory), self.region)
        return self._inventory

    def _process_instance(self, instance: dict[str, Any]) -> VMInventoryItem:
        """Convert raw EC2 instance dict into a VMInventoryItem."""
        tags = {t["Key"]: t["Value"] for t in instance.get("Tags", [])}
        classification, priority, hours = classify_workload(instance)
        resources = get_recommended_resources(instance.get("InstanceType", "t3.medium"))

        notes: list[str] = []
        if classification == "stateful":
            notes.append("Requires PersistentVolumeClaim in Kubernetes")
            notes.append("Consider StatefulSet instead of Deployment")
        else:
            notes.append("Suitable for Kubernetes Deployment")
            notes.append("Ensure application is 12-factor compliant")

        launch_time = instance.get("LaunchTime")
        launch_time_str = launch_time.isoformat() if hasattr(launch_time, "isoformat") else str(launch_time)

        return VMInventoryItem(
            instance_id=instance["InstanceId"],
            instance_type=instance.get("InstanceType", "unknown"),
            state=instance.get("State", {}).get("Name", "unknown"),
            private_ip=instance.get("PrivateIpAddress", ""),
            public_ip=instance.get("PublicIpAddress"),
            region=self.region,
            availability_zone=instance.get("Placement", {}).get("AvailabilityZone", ""),
            platform=instance.get("Platform", "linux"),
            tags=tags,
            volumes=self._get_volume_details(instance.get("BlockDeviceMappings", [])),
            security_groups=[sg["GroupId"] for sg in instance.get("SecurityGroups", [])],
            subnet_id=instance.get("SubnetId", ""),
            vpc_id=instance.get("VpcId", ""),
            launch_time=launch_time_str,
            workload_classification=classification,
            migration_priority=priority,
            migration_complexity="high" if classification == "stateful" else "low",
            estimated_migration_hours=hours,
            recommended_k8s_resources=resources,
            migration_notes=notes,
        )

    def build_migration_plan(self) -> MigrationPlan:
        """Build a complete migration plan from the scanned inventory."""
        if not self._inventory:
            self.scan()

        stateless = [v for v in self._inventory if v.workload_classification == "stateless"]
        stateful = [v for v in self._inventory if v.workload_classification == "stateful"]
        high = [v for v in self._inventory if v.migration_priority == "high"]
        medium = [v for v in self._inventory if v.migration_priority == "medium"]
        low = [v for v in self._inventory if v.migration_priority == "low"]
        total_hours = sum(v.estimated_migration_hours for v in self._inventory)

        waves = [
            {
                "wave": 1,
                "description": "Stateless, high-priority workloads — quick wins",
                "vms": [v.instance_id for v in stateless if v.migration_priority == "high"],
                "approach": "Lift-and-shift to Kubernetes Deployment",
            },
            {
                "wave": 2,
                "description": "Remaining stateless workloads",
                "vms": [v.instance_id for v in stateless if v.migration_priority != "high"],
                "approach": "Containerise and deploy as Kubernetes Deployment",
            },
            {
                "wave": 3,
                "description": "Stateful workloads — requires careful planning",
                "vms": [v.instance_id for v in stateful],
                "approach": "Migrate to StatefulSet with PVC, or managed DB service",
            },
        ]

        prerequisites = [
            "EKS cluster provisioned and accessible (terraform/aws/)",
            "Container registry (ECR) configured",
            "Helm 3 installed and configured",
            "kubectl configured with EKS cluster context",
            "CI/CD pipeline configured (.github/workflows/ci.yml)",
            "Monitoring stack deployed (observability/)",
            "Network policies applied",
            "RBAC roles configured",
            "Persistent storage classes provisioned",
        ]

        return MigrationPlan(
            scan_timestamp=datetime.utcnow().isoformat() + "Z",
            region=self.region,
            total_vms=len(self._inventory),
            stateless_count=len(stateless),
            stateful_count=len(stateful),
            high_priority=len(high),
            medium_priority=len(medium),
            low_priority=len(low),
            estimated_total_hours=total_hours,
            vms=self._inventory,
            migration_waves=waves,
            prerequisites=prerequisites,
        )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    import json
    import argparse

    parser = argparse.ArgumentParser(description="Scan EC2 VMs and build a migration plan")
    parser.add_argument("--region", default="eu-west-2", help="AWS region")
    parser.add_argument("--output", default="migration_plan.json", help="Output JSON file")
    args = parser.parse_args()

    scanner = VMInventoryScanner(region=args.region)
    plan = scanner.build_migration_plan()

    with open(args.output, "w") as fh:
        json.dump(plan.to_dict(), fh, indent=2, default=str)

    print(f"Migration plan written to {args.output}")
    print(f"Total VMs: {plan.total_vms}")
    print(f"Stateless: {plan.stateless_count} | Stateful: {plan.stateful_count}")
    print(f"Estimated total hours: {plan.estimated_total_hours}")


if __name__ == "__main__":
    main()
