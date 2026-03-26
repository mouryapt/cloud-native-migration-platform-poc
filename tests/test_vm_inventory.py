"""
Tests for migration/vm_inventory_scanner.py

Covers:
- EC2 scanning via moto mock
- Workload classification (stateless/stateful)
- Priority assignment
- Migration plan structure
- Edge cases
"""

from __future__ import annotations

import os
import sys

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from migration.vm_inventory_scanner import (
    VMInventoryScanner,
    classify_workload,
    get_recommended_resources,
    VolumeInfo,
    VMInventoryItem,
    MigrationPlan,
)


# ---------------------------------------------------------------------------
# Unit tests for classify_workload()
# ---------------------------------------------------------------------------

class TestClassifyWorkload:
    """Tests for the classify_workload() function."""

    def _make_instance(self, instance_type="t3.medium", tags=None, volumes=1):
        tags = tags or []
        return {
            "InstanceType": instance_type,
            "Tags": tags,
            "BlockDeviceMappings": [{"Ebs": {"VolumeId": f"vol-{i}"}} for i in range(volumes)],
        }

    def test_web_tag_is_stateless(self):
        instance = self._make_instance(tags=[{"Key": "Role", "Value": "web"}])
        classification, _, _ = classify_workload(instance)
        assert classification == "stateless"

    def test_api_tag_is_stateless(self):
        instance = self._make_instance(tags=[{"Key": "Role", "Value": "api"}])
        classification, _, _ = classify_workload(instance)
        assert classification == "stateless"

    def test_database_tag_is_stateful(self):
        instance = self._make_instance(tags=[{"Key": "Role", "Value": "database"}])
        classification, _, _ = classify_workload(instance)
        assert classification == "stateful"

    def test_postgres_in_name_is_stateful(self):
        instance = self._make_instance(tags=[{"Key": "Name", "Value": "postgres-primary"}])
        classification, _, _ = classify_workload(instance)
        assert classification == "stateful"

    def test_redis_tag_is_stateful(self):
        instance = self._make_instance(tags=[{"Key": "Name", "Value": "redis-cluster"}])
        classification, _, _ = classify_workload(instance)
        assert classification == "stateful"

    def test_multiple_volumes_is_stateful(self):
        instance = self._make_instance(volumes=3)
        classification, _, _ = classify_workload(instance)
        assert classification == "stateful"

    def test_r5_instance_type_is_stateful(self):
        instance = self._make_instance(instance_type="r5.large")
        classification, _, _ = classify_workload(instance)
        assert classification == "stateful"

    def test_web_tag_gives_high_priority(self):
        instance = self._make_instance(tags=[{"Key": "Role", "Value": "web"}])
        _, priority, _ = classify_workload(instance)
        assert priority == "high"

    def test_database_tag_gives_low_priority(self):
        instance = self._make_instance(tags=[{"Key": "Name", "Value": "mysql-db"}])
        _, priority, _ = classify_workload(instance)
        assert priority == "low"

    def test_stateful_hours_are_higher(self):
        stateless = self._make_instance(tags=[{"Key": "Role", "Value": "api"}])
        stateful = self._make_instance(tags=[{"Key": "Name", "Value": "postgres"}])
        _, _, hours_stateless = classify_workload(stateless)
        _, _, hours_stateful = classify_workload(stateful)
        assert hours_stateful > hours_stateless


# ---------------------------------------------------------------------------
# Unit tests for get_recommended_resources()
# ---------------------------------------------------------------------------

class TestGetRecommendedResources:
    def test_known_instance_type(self):
        resources = get_recommended_resources("t3.medium")
        assert "requests" in resources
        assert "limits" in resources
        assert "cpu" in resources["requests"]
        assert "memory" in resources["requests"]

    def test_unknown_instance_type_returns_defaults(self):
        resources = get_recommended_resources("x99.massive")
        assert resources["requests"]["cpu"] == "500m"
        assert "Gi" in resources["requests"]["memory"] or "Mi" in resources["requests"]["memory"]


# ---------------------------------------------------------------------------
# Integration tests using moto
# ---------------------------------------------------------------------------

class TestVMInventoryScanner:
    """Tests using moto-mocked EC2."""

    @mock_aws
    def test_scan_returns_instances(self, populated_ec2):
        client, instance_ids = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        inventory = scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        assert len(inventory) > 0

    @mock_aws
    def test_inventory_items_have_required_fields(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        inventory = scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        for item in inventory:
            assert item.instance_id.startswith("i-")
            assert item.instance_type != ""
            assert item.workload_classification in ("stateless", "stateful")
            assert item.migration_priority in ("high", "medium", "low")

    @mock_aws
    def test_build_migration_plan_returns_plan_object(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        plan = scanner.build_migration_plan()
        assert isinstance(plan, MigrationPlan)
        assert plan.total_vms > 0

    @mock_aws
    def test_migration_plan_has_waves(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        plan = scanner.build_migration_plan()
        assert len(plan.migration_waves) == 3

    @mock_aws
    def test_migration_plan_to_dict(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        plan = scanner.build_migration_plan()
        d = plan.to_dict()
        assert "summary" in d
        assert "vms" in d
        assert "migration_waves" in d
        assert "prerequisites" in d

    @mock_aws
    def test_migration_plan_prerequisites_non_empty(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        plan = scanner.build_migration_plan()
        assert len(plan.prerequisites) > 0

    @mock_aws
    def test_stateless_and_stateful_counts_add_up(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        plan = scanner.build_migration_plan()
        assert plan.stateless_count + plan.stateful_count == plan.total_vms

    @mock_aws
    def test_vm_inventory_item_to_dict(self, populated_ec2):
        client, _ = populated_ec2
        scanner = VMInventoryScanner(region="eu-west-2")
        scanner.ec2 = client
        inventory = scanner.scan(filters=[{"Name": "instance-state-name", "Values": ["running"]}])
        assert len(inventory) > 0
        d = inventory[0].to_dict()
        assert "instance_id" in d
        assert "workload_classification" in d
        assert "recommended_k8s_resources" in d
